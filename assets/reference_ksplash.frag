#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float uTime;
    float uProgress;
    float uTipR;
    float uSweep;
    float uAlpha;
    float uViewAspect;
    float uBgAspect;
    float uBlurAspect;
    vec2 uCanvasSize;
    vec2 uTip;
    vec2 uOffset;
    vec4 uWordRect;
};

layout(binding = 1) uniform sampler2D bg;
layout(binding = 2) uniform sampler2D bgBlur;
layout(binding = 3) uniform sampler2D mapTex;

// Baked map constants (must match bake_maps.py)
const float SDF_MIN = -70.0;
const float SDF_MAX = 50.0;
const float RADIUS  = 60.0;
const float BEVEL   = 19.0;                       // polished edge bevel width, units
const float EDGE_AA = 1.15;
const vec2  EXTRUDE_DIR = vec2(0.3714, 0.9285);   // normalize(0.40, 1.0)
const float EXTRUDE_DEPTH = 27.0;

vec2 coverUV(vec2 suv, float imgAspect) {
    vec2 r = suv;
    if (imgAspect > uViewAspect) {
        // image wider than view: crop left/right
        r.x = 0.5 + (suv.x - 0.5) * (uViewAspect / imgAspect);
    } else {
        // image taller than view: crop top/bottom
        r.y = 0.5 + (suv.y - 0.5) * (imgAspect / uViewAspect);
    }
    return clamp(r, vec2(0.0008), vec2(0.9992));
}

vec3 bgSharpAt(vec2 suv) {
    return texture(bg, coverUV(suv, uBgAspect)).rgb;
}

vec3 bgSoftAt(vec2 suv) {
    return texture(bgBlur, coverUV(suv, uBlurAspect)).rgb;
}

float sdfAt(vec2 p) {
    float u = texture(mapTex, p / uCanvasSize).r;
    return SDF_MIN + u * (SDF_MAX - SDF_MIN);
}

float revealAt(vec2 p) {
    return texture(mapTex, p / uCanvasSize).g;
}

float shapeAt(vec2 p) {
    float d = sdfAt(p);
    if (uTipR > 0.01) {
        d = min(d, length(p - uTip) - uTipR);
    }
    return d;
}

float hash12(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
}

void main() {
    vec2 uv = qt_TexCoord0;
    vec2 wordUV = (uv - uWordRect.xy) / uWordRect.zw;   // 0..1 across the baked map canvas
    vec3 base = bgSharpAt(uv);

    // outside the baked canvas: plain wallpaper
    if (wordUV.x < 0.002 || wordUV.x > 0.998 || wordUV.y < 0.004 || wordUV.y > 0.996) {
        fragColor = vec4(base * qt_Opacity, qt_Opacity);
        return;
    }

    vec2 P = wordUV * uCanvasSize - uOffset;            // glyph canvas space, SVG units
    float dF = shapeAt(P);                               // front glyph (with writing droplet)

    // far enough from the glyph: no shadow/glow/side can reach here
    if (dF > 60.0) {
        fragColor = vec4(base * qt_Opacity, qt_Opacity);
        return;
    }

    // ---------- write-on reveal (swept pen disk, never jumps at crossings) ----------
    float rev = revealAt(P);
    float revF = smoothstep(rev - 0.0045, rev + 0.0045, uProgress);
    float dTip = length(P - uTip);
    float tipActive = step(0.01, uTipR);
    float tipMask = tipActive * (1.0 - smoothstep(uTipR - 1.3, uTipR + 1.3, dTip));
    float showF = max(revF, tipMask);

    float inFront = 1.0 - smoothstep(-EDGE_AA, EDGE_AA, dF);
    float frontA = inFront * showF;

    // ---------- soft shadow + cool halo ----------
    vec2 so = vec2(7.0, 21.0);
    float dSh = sdfAt(P - so);
    float revealSh = revealAt(P - so);
    float revSh = smoothstep(revealSh - 0.0045, revealSh + 0.0045, uProgress);
    float shWide  = (1.0 - smoothstep(-8.0, 30.0, dSh)) * revSh;
    float shTight = (1.0 - smoothstep(-2.0, 13.0, dSh)) * revSh;
    float shA = clamp(shWide * 0.30 + shTight * 0.15, 0.0, 0.55);

    vec3 col = base;
    col *= (1.0 - shA);
    float halo = exp(-max(dF, 0.0) / 11.0) * showF;
    col += vec3(0.74, 0.86, 1.0) * halo * 0.12;

    // ---------- extruded glass side wall (thickness below) ----------
    vec2 backP = P - EXTRUDE_DIR * EXTRUDE_DEPTH;
    vec2 midP  = P - EXTRUDE_DIR * (EXTRUDE_DEPTH * 0.5);
    float dSide = min(sdfAt(backP), sdfAt(midP));
    float inSide = (1.0 - smoothstep(-EDGE_AA, EDGE_AA, dSide)) * (1.0 - inFront);
    float revealS = revealAt(midP);
    float revS = smoothstep(revealS - 0.0045, revealS + 0.0045, uProgress);
    float sideA = inSide * revS;
    if (sideA > 0.001) {
        vec3 sbg = bgSoftAt(uv + (EXTRUDE_DIR * 6.0) / uCanvasSize * uWordRect.zw);
        vec3 sideCol = sbg * 0.58 + vec3(0.56, 0.72, 0.99) * 0.24;
        // thin bright caustic rim along the back silhouette
        float rimB = smoothstep(0.0, 2.4, -dSide) * (1.0 - smoothstep(2.4, 8.5, -dSide));
        sideCol += vec3(0.86, 0.93, 1.0) * rimB * 0.46;
        // ambient occlusion where the wall meets the front face
        float contact = smoothstep(0.0, 14.0, dF);
        sideCol *= mix(0.80, 1.0, contact);
        col = mix(col, sideCol, sideA * 0.96);
    }

    // ---------- front face: one flat glass plate with polished bevel ----------
    if (frontA > 0.001) {
        // outward unit gradient from the SDF
        float h = 2.4;
        float gx = shapeAt(P + vec2(h, 0.0)) - shapeAt(P - vec2(h, 0.0));
        float gy = shapeAt(P + vec2(0.0, h)) - shapeAt(P - vec2(0.0, h));
        vec2 g = vec2(gx, gy);
        g /= max(length(g), 1e-4);

        float dIn = -dF;                                  // interior distance from boundary
        float tb = 1.0 - smoothstep(0.0, BEVEL, dIn);     // 1 at border -> 0 on the flat face
        float k = 2.25 * tb * tb;                         // bevel normal tilt
        vec3 N = normalize(vec3(g * k, 1.0));

        // writing droplet: sphere normal where the glass bead is present
        float tipW = tipActive * (1.0 - smoothstep(uTipR - 1.2, uTipR + 1.2, dTip));
        if (tipW > 0.001) {
            float rhoT = clamp(dTip, 0.0, uTipR);
            vec2 radT = (P - uTip) / max(dTip, 1e-3);
            float zT = sqrt(max(uTipR * uTipR - rhoT * rhoT, 1.0));
            vec3 NT = normalize(vec3(radT * (rhoT / zT), 1.0));
            N = normalize(mix(N, NT, tipW));
        }
        float fres = pow(1.0 - clamp(N.z, 0.0, 1.0), 2.4);

        // flat face: clear glass with slight lens magnification of the frosted
        // background; the bevel bends it with a touch of chromatic dispersion
        vec2 glassCenter = uWordRect.xy + uWordRect.zw * (vec2(1424.03, 545.14) / uCanvasSize);
        vec2 lu = uv + (uv - glassCenter) * 0.055;
        vec2 duv = (N.xy * 36.0) / uCanvasSize * uWordRect.zw;
        vec3 refr;
        refr.r = bgSoftAt(lu + duv * 0.84).r;
        refr.g = bgSoftAt(lu + duv * 1.00).g;
        refr.b = bgSoftAt(lu + duv * 1.18).b;

        // clear cool glass body: milkiness mostly at the bevel, clearer in the face
        vec3 keyDir = normalize(vec3(-0.38, -0.58, 0.72));
        float dif = 0.5 + 0.5 * dot(N, keyDir);
        vec3 body = mix(refr * 1.07, vec3(0.88, 0.94, 1.0), 0.20 + 0.14 * tb);
        body *= 0.90 + 0.20 * dif;
        body *= 1.0 - 0.06 * (P.y / uCanvasSize.y - 0.45);
        body += vec3(0.35, 0.58, 1.0) * 0.07;

        // inner edge: thin cool refraction line + soft inner shading (slab thickness)
        float edgeLine = 1.0 - smoothstep(0.0, 3.4, dIn);
        body = mix(body, body * vec3(0.72, 0.81, 0.97), edgeLine * 0.42);
        float innerShade = 1.0 - smoothstep(0.0, BEVEL * 1.5, dIn);
        body *= mix(1.0, 0.82, innerShade * 0.55);

        // bright polished glass edge: crisp inner gleam, stronger on lit edges
        vec2 litDir = normalize(vec2(-0.55, -0.80));
        float lit = smoothstep(-0.35, 0.65, dot(g, litDir));
        float rimIn = exp(-((dIn - 7.0) * (dIn - 7.0)) / (2.6 * 2.6));
        body += vec3(0.90, 0.96, 1.0) * rimIn * (0.11 + 0.40 * lit) * (0.6 + 0.4 * dif);

        // cool caustic gleam on the shadowed inner edge (opposite side)
        float lit2 = smoothstep(-0.30, 0.70, dot(g, normalize(vec2(0.52, 0.85))));
        body += vec3(0.62, 0.80, 1.0) * rimIn * lit2 * 0.22;

        // soft window-reflection streaks across the glass surface
        float r1 = (P.x * 0.50 + P.y * 0.87 - 1250.0) / uCanvasSize.x;
        float refl = smoothstep(0.060, 0.022, abs(r1 - 0.10)) * 0.16
                   + smoothstep(0.024, 0.006, abs(r1 - 0.30)) * 0.11;
        refl *= 0.55 + 0.45 * lit;
        body += vec3(0.88, 0.95, 1.0) * refl;

        // broad diagonal sheen across the flat plate
        float fd = (P.x * 0.32 + P.y * 0.95 - 760.0) / 300.0;
        body += vec3(0.90, 0.95, 1.0) * 0.035 * exp(-fd * fd);

        // fresnel rim reflection
        body += vec3(0.86, 0.94, 1.0) * fres * 0.55;

        // specular highlights
        vec3 L1 = normalize(vec3(-0.50, -0.78, 0.56));
        vec3 H1 = normalize(L1 + vec3(0.0, 0.0, 1.0));
        float ndh = max(dot(N, H1), 0.0);
        float shimmer = 0.5 + 0.5 * sin(uTime * 0.85);
        float s1  = pow(ndh, 70.0);
        float s1b = pow(ndh, 8.0);
        body += vec3(0.96, 0.985, 1.0) * (s1 * (0.72 + 0.15 * shimmer) + s1b * 0.13);

        vec3 L2 = normalize(vec3(0.55, 0.62, 0.42));
        vec3 H2 = normalize(L2 + vec3(0.0, 0.0, 1.0));
        float s2 = pow(max(dot(N, H2), 0.0), 22.0);
        body += vec3(0.74, 0.86, 1.0) * s2 * 0.14;

        // travelling light sweep
        if (uSweep >= 0.0) {
            float sx = P.x - (uSweep * 1.30 - 0.15) * uCanvasSize.x + P.y * 0.22;
            float band = exp(-(sx * sx) / (105.0 * 105.0));
            vec3 Hs = normalize(normalize(vec3(-0.55, -0.35, 0.76)) + vec3(0.0, 0.0, 1.0));
            float s3 = pow(max(dot(N, Hs), 0.0), 18.0);
            body += vec3(1.0) * band * (0.16 + s3 * 0.50 + fres * 0.30);
        }

        col = mix(col, body, frontA);
    }

    // subtle dither to kill gradient banding
    float n = hash12(uv * vec2(1920.0, 1080.0));
    col += (n - 0.5) * 0.006;

    col = mix(base, col, uAlpha);
    col = clamp(col, 0.0, 1.0);
    fragColor = vec4(col * qt_Opacity, qt_Opacity);
}
