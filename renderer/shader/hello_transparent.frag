#version 300 es
precision highp float;
precision highp sampler2D;

out vec4 fragColor; // premultiplied RGBA

uniform vec2  uSize;
uniform sampler2D uMap;
uniform float uZoom;
uniform float uProgress;
uniform float uTipR;
uniform vec2  uTip;
uniform float uSweep;
uniform vec3  uTint;
uniform vec3  uTintDeep;
uniform vec3  uTintLight;

const float CANVAS_W = 2848.06;
const float CANVAS_H = 1090.27;
const vec2  CANVAS = vec2(CANVAS_W, CANVAS_H);
const float SDF_MIN = -70.0;
const float SDF_MAX = 50.0;
const float BEVEL = 19.0;
const float EDGE_AA = 1.15;
const vec2  EXTRUDE_DIR = vec2(0.3714, 0.9285);
const float EXTRUDE_DEPTH = 27.0;

float sdfAt(vec2 P) {
    float u = texture(uMap, P / CANVAS).r;
    return SDF_MIN + u * (SDF_MAX - SDF_MIN);
}

float revealAt(vec2 P) {
    return texture(uMap, P / CANVAS).g;
}

float shapeAt(vec2 P) {
    float d = sdfAt(P);
    if (uTipR > 0.01) {
        d = min(d, length(P - uTip) - uTipR);
    }
    return d;
}

void over(inout vec4 dst, vec4 src) { // src over dst, premultiplied
    dst = src + dst * (1.0 - src.a);
}

void main() {
    vec2 uv = vec2(gl_FragCoord.x / uSize.x, 1.0 - gl_FragCoord.y / uSize.y); // top-left origin
    vec2 P = (uv - 0.5) * CANVAS / uZoom + CANVAS * 0.5;

    vec4 col = vec4(0.0);

    float dF = shapeAt(P);
    if (dF > 60.0) {
        fragColor = vec4(0.0);
        return;
    }

    // ---------- write-on reveal (swept pen disk) ----------
    float rev = revealAt(P);
    float revF = smoothstep(rev - 0.0045, rev + 0.0045, uProgress);
    float dTip = length(P - uTip);
    float tipActive = step(0.01, uTipR);
    float tipMask = tipActive * (1.0 - smoothstep(uTipR - 1.3, uTipR + 1.3, dTip));
    float showF = max(revF, tipMask);
    float inFront = 1.0 - smoothstep(-EDGE_AA, EDGE_AA, dF);
    float frontA = inFront * showF;

    // ---------- 1. soft drop shadow (black) ----------
    vec2 so = vec2(7.0, 21.0);
    float dSh = sdfAt(P - so);
    float revSh = smoothstep(revealAt(P - so) - 0.0045, revealAt(P - so) + 0.0045, uProgress);
    float shWide  = (1.0 - smoothstep(-8.0, 30.0, dSh)) * revSh;
    float shTight = (1.0 - smoothstep(-2.0, 13.0, dSh)) * revSh;
    float shA = clamp(shWide * 0.38 + shTight * 0.18, 0.0, 0.60) * (1.0 - inFront);
    over(col, vec4(0.0, 0.0, 0.0, shA));

    // ---------- 2. soft halo ----------
    float halo = exp(-max(dF, 0.0) / 11.0) * showF * (1.0 - inFront);
    float hA = halo * 0.12;
    over(col, vec4(mix(uTintLight, uTint, 0.35) * hA, hA));

    // ---------- 3. extruded glass side wall ----------
    vec2 backP = P - EXTRUDE_DIR * EXTRUDE_DEPTH;
    vec2 midP  = P - EXTRUDE_DIR * (EXTRUDE_DEPTH * 0.5);
    float dSide = min(sdfAt(backP), sdfAt(midP));
    float inSide = (1.0 - smoothstep(-EDGE_AA, EDGE_AA, dSide)) * (1.0 - inFront);
    float revS = smoothstep(revealAt(midP) - 0.0045, revealAt(midP) + 0.0045, uProgress);
    float sideMask = inSide * revS;
    if (sideMask > 0.001) {
        float rimB = smoothstep(0.0, 2.4, -dSide) * (1.0 - smoothstep(2.4, 8.5, -dSide));
        float contact = smoothstep(0.0, 14.0, dF);
        vec3 sideCol = mix(uTintDeep * 0.95, uTint * 0.96, 0.35);
        float sideA = 0.46 + rimB * 0.40;
        sideCol = mix(sideCol, uTintLight, rimB * 0.86);
        sideCol *= mix(0.76, 1.0, contact);
        sideA = clamp(sideA, 0.0, 0.92) * sideMask;
        over(col, vec4(sideCol * sideA, sideA));
    }

    // ---------- 4. front glass plate ----------
    if (frontA > 0.001) {
        float h = 2.4;
        float gx = shapeAt(P + vec2(h, 0.0)) - shapeAt(P - vec2(h, 0.0));
        float gy = shapeAt(P + vec2(0.0, h)) - shapeAt(P - vec2(0.0, h));
        vec2 g = vec2(gx, gy);
        g /= max(length(g), 1e-4);

        float dIn = -dF;
        float tb = 1.0 - smoothstep(0.0, BEVEL, dIn);
        float k = 2.25 * tb * tb;
        vec3 N = normalize(vec3(g * k, 1.0));

        // writing bead: sphere normal
        float tipW = tipActive * (1.0 - smoothstep(uTipR - 1.2, uTipR + 1.2, dTip));
        if (tipW > 0.001) {
            float rhoT = clamp(dTip, 0.0, uTipR);
            vec2 radT = (P - uTip) / max(dTip, 1e-3);
            float zT = sqrt(max(uTipR * uTipR - rhoT * rhoT, 1.0));
            vec3 NT = normalize(vec3(radT * (rhoT / zT), 1.0));
            N = normalize(mix(N, NT, tipW));
        }
        float fres = pow(1.0 - clamp(N.z, 0.0, 1.0), 2.4);

        vec3 keyDir = normalize(vec3(-0.38, -0.58, 0.72));
        float dif = 0.5 + 0.5 * dot(N, keyDir);

        vec3 bodyCol = mix(uTint, uTintLight, 0.36 + 0.30 * dif);
        float bodyA = 0.22 + 0.16 * tb + 0.06 * dif;

        float edgeLine = 1.0 - smoothstep(0.0, 3.4, dIn);
        bodyCol = mix(bodyCol, uTintDeep, edgeLine * 0.55);
        bodyA += edgeLine * 0.16;
        float innerShade = 1.0 - smoothstep(0.0, BEVEL * 1.5, dIn);
        bodyCol *= mix(1.0, 0.90, innerShade * 0.55);

        vec2 litDir = normalize(vec2(-0.55, -0.80));
        float lit = smoothstep(-0.35, 0.65, dot(g, litDir));
        float rimIn = exp(-((dIn - 7.0) * (dIn - 7.0)) / (2.6 * 2.6));
        float lit2 = smoothstep(-0.30, 0.70, dot(g, normalize(vec2(0.52, 0.85))));

        vec4 layer = vec4(bodyCol * bodyA, bodyA);

        float aCa = rimIn * lit2 * 0.34;
        over(layer, vec4(mix(uTintDeep, uTint, 0.30) * 0.90 * aCa, aCa));

        float aRim = clamp(rimIn * (0.14 + 0.55 * lit) * (0.6 + 0.4 * dif), 0.0, 0.92);
        over(layer, vec4(mix(uTintLight, vec3(1.0), 0.35) * aRim, aRim));

        float aFres = clamp(fres * 0.60, 0.0, 0.92);
        over(layer, vec4(mix(uTintLight, vec3(1.0), 0.70) * aFres, aFres));

        float r1 = (P.x * 0.50 + P.y * 0.87 - 1250.0) / CANVAS_W;
        float refl = smoothstep(0.060, 0.022, abs(r1 - 0.10)) * 0.26
                   + smoothstep(0.024, 0.006, abs(r1 - 0.30)) * 0.18;
        refl *= 0.55 + 0.45 * lit;
        over(layer, vec4(uTintLight * refl, refl));

        float fd = (P.x * 0.32 + P.y * 0.95 - 760.0) / 300.0;
        float aSheen = 0.07 * exp(-fd * fd);
        over(layer, vec4(uTintLight * aSheen, aSheen));

        vec3 L1 = normalize(vec3(-0.50, -0.78, 0.56));
        vec3 H1 = normalize(L1 + vec3(0.0, 0.0, 1.0));
        float ndh = max(dot(N, H1), 0.0);
        float s1 = pow(ndh, 70.0);
        float s1b = pow(ndh, 8.0);
        float aS1 = clamp(s1 * 0.95 + s1b * 0.28, 0.0, 0.97);
        over(layer, vec4(mix(vec3(1.0), uTintLight, 0.25) * aS1, aS1));

        vec3 L2 = normalize(vec3(0.55, 0.62, 0.42));
        vec3 H2 = normalize(L2 + vec3(0.0, 0.0, 1.0));
        float s2 = pow(max(dot(N, H2), 0.0), 22.0);
        float aS2 = clamp(s2 * 0.30, 0.0, 0.68);
        over(layer, vec4(mix(uTint, vec3(1.0), 0.50) * aS2, aS2));

        if (uSweep >= 0.0) {
            float sx = P.x - (uSweep * 1.30 - 0.15) * CANVAS_W + P.y * 0.22;
            float band = exp(-(sx * sx) / (105.0 * 105.0));
            vec3 Hs = normalize(normalize(vec3(-0.55, -0.35, 0.76)) + vec3(0.0, 0.0, 1.0));
            float s3 = pow(max(dot(N, Hs), 0.0), 18.0);
            float aSw = clamp(band * (0.28 + s3 * 0.60 + fres * 0.40), 0.0, 0.94);
            over(layer, vec4(vec3(1.0) * aSw, aSw));
        }

        layer *= frontA;
        over(col, layer);
    }

    col.rgb = min(col.rgb, vec3(1.0));
    col.a = clamp(col.a, 0.0, 1.0);
    fragColor = col;
}
