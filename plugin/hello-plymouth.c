/*
 * hello-plymouth.c - Plymouth splash plugin for the transparent liquid-glass
 * "hello" animation driven by boot progress.
 *
 * - loads a wallpaper PNG (scaled/cropped once per display with cairo)
 * - loads a pre-baked frame container (frames.bin, zlib-compressed premult
 *   ARGB8888 frames, see renderer/container.py)
 * - smooths Plymouth's jumpy boot progress with an exponential chase and
 *   blits the corresponding frame over the wallpaper
 * - holds become_idle() until the animation has reached the final frame
 *
 * SPDX-License-Identifier: MIT
 */

#include <assert.h>
#include <errno.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <cairo/cairo.h>
#include <zlib.h>

#include "ply-boot-splash-plugin.h"
#include "ply-buffer.h"
#include "ply-event-loop.h"
#include "ply-key-file.h"
#include "ply-list.h"
#include "ply-logger.h"
#include "ply-pixel-buffer.h"
#include "ply-pixel-display.h"
#include "ply-trigger.h"
#include "ply-utils.h"

#define CONTAINER_MAGIC_V1 "HLGP0001"
#define CONTAINER_MAGIC_V2 "HLGP0002"
#define CONTAINER_HEADER_V1_SIZE (8 + 6 * 4)
#define CONTAINER_HEADER_V2_SIZE (8 + 7 * 4)
#define MAX_DELTA_CHAIN 48
#define DEFAULT_IMAGE_DIR "/usr/share/plymouth/themes/hello-plymouth"

typedef struct _view view_t;

struct _view
{
        ply_boot_splash_plugin_t *plugin;
        ply_pixel_display_t      *display;
        ply_pixel_buffer_t       *background;
        unsigned long             width;
        unsigned long             height;

        /* cached rescaled overlay for displays whose size differs from the
         * design screen the frames were laid out for */
        uint32_t                 *scaled;
        unsigned long             scaled_w;
        unsigned long             scaled_h;
        uint32_t                  scaled_frame;
        bool                      scaled_valid;

        view_t                   *next;
};

struct _ply_boot_splash_plugin
{
        ply_event_loop_t      *loop;
        ply_boot_splash_mode_t mode;

        char                  *image_dir;
        char                  *wallpaper_path;
        char                  *frames_path;
        double                 smooth_tau;
        double                 tick_period;
        double                 settle_tau;
        double                 overlay_valign;
        double                 deadline;   /* hard deadline while idling */

        /* frame container */
        FILE                  *frames_fp;
        uint32_t               frame_w;
        uint32_t               frame_h;
        uint32_t               frame_count;
        uint32_t               design_w;
        uint32_t               design_h;
        uint32_t               keyframe_every;
        int                    container_version;
        uint32_t              *comp_sizes;
        long long             *comp_offsets;
        uint32_t              *key_sizes;
        long long             *key_offsets;
        uint32_t               max_comp_size;
        uint8_t               *comp_buf;
        uint8_t               *delta_buf;
        size_t                 delta_buf_cap;
        uint32_t              *frame_argb;   /* decoded current frame */
        size_t                 frame_bytes;
        bool                   frames_loaded;
        bool                   have_frame;
        uint32_t               cur_frame;

        /* progress smoothing */
        double                 target;      /* latest boot progress (monotonic) */
        double                 displayed;   /* smoothed progress being shown */
        double                 last_tick;
        bool                   timer_armed;
        bool                   idle_requested;
        ply_trigger_t         *idle_trigger;

        bool                   is_visible;
        bool                   is_idle;

        view_t                *views;
};

/* ---- forward declarations ---- */
static void on_tick (void *user_data, ply_event_loop_t *loop);
static void detach_from_event_loop (ply_boot_splash_plugin_t *plugin);


/* =========================================================================
 * frame container
 * ========================================================================= */

static uint32_t
read_u32_le (const uint8_t *p)
{
        return (uint32_t) p[0] | ((uint32_t) p[1] << 8) |
               ((uint32_t) p[2] << 16) | ((uint32_t) p[3] << 24);
}

static bool
load_frames (ply_boot_splash_plugin_t *plugin)
{
        uint8_t head8[8];
        uint8_t rest[CONTAINER_HEADER_V2_SIZE - 8];
        uint32_t count, key_count = 0, max_size = 0;
        uint32_t *sizes = NULL, *ksizes = NULL;
        long long *offsets = NULL, *koffsets = NULL;
        long long pos;
        uint32_t i, header_size;
        bool v2 = false;

        if (plugin->frames_loaded)
                return plugin->frames_fp != NULL;

        plugin->frames_loaded = true;
        plugin->frames_fp = fopen (plugin->frames_path, "rb");
        if (plugin->frames_fp == NULL) {
                ply_trace ("hello-plymouth: cannot open %s: %s", plugin->frames_path, strerror (errno));
                return false;
        }

        if (fread (head8, 1, 8, plugin->frames_fp) != 8) {
                ply_trace ("hello-plymouth: short container header in %s", plugin->frames_path);
                goto fail;
        }
        if (memcmp (head8, CONTAINER_MAGIC_V2, 8) == 0) {
                v2 = true;
                header_size = CONTAINER_HEADER_V2_SIZE;
        } else if (memcmp (head8, CONTAINER_MAGIC_V1, 8) == 0) {
                header_size = CONTAINER_HEADER_V1_SIZE;
        } else {
                ply_trace ("hello-plymouth: bad container magic in %s", plugin->frames_path);
                goto fail;
        }
        if (fread (rest, 1, header_size - 8, plugin->frames_fp) != header_size - 8)
                goto fail;

        plugin->frame_w = read_u32_le (rest + 0);
        plugin->frame_h = read_u32_le (rest + 4);
        count = read_u32_le (rest + 8);
        plugin->design_w = read_u32_le (rest + 12);
        plugin->design_h = read_u32_le (rest + 16);
        plugin->keyframe_every = v2 ? read_u32_le (rest + 24) : 1;
        if (plugin->keyframe_every == 0)
                plugin->keyframe_every = 1;
        plugin->container_version = v2 ? 2 : 1;

        if (count == 0 || plugin->frame_w == 0 || plugin->frame_h == 0 ||
            plugin->frame_w > 8192 || plugin->frame_h > 8192 || count > 4096) {
                ply_trace ("hello-plymouth: implausible container dimensions %ux%u x%u",
                           plugin->frame_w, plugin->frame_h, count);
                goto fail;
        }
        if (plugin->design_w == 0 || plugin->design_h == 0) {
                plugin->design_w = plugin->frame_w;
                plugin->design_h = plugin->frame_h;
        }

        plugin->frame_count = count;
        sizes = calloc (count, sizeof (uint32_t));
        offsets = calloc (count, sizeof (long long));
        if (!sizes || !offsets)
                goto fail;
        if (fread (sizes, sizeof (uint32_t), count, plugin->frames_fp) != count)
                goto fail;

        if (v2) {
                if (count > 1)
                        key_count = (count - 1) / plugin->keyframe_every;
                if (key_count > 0) {
                        ksizes = calloc (key_count, sizeof (uint32_t));
                        koffsets = calloc (key_count, sizeof (long long));
                        if (!ksizes || !koffsets)
                                goto fail;
                        if (fread (ksizes, sizeof (uint32_t), key_count, plugin->frames_fp) != key_count)
                                goto fail;
                }
        }

        pos = (long long) header_size + (long long) count * 4 + (long long) key_count * 4;
        for (i = 0; i < count; i++) {
                offsets[i] = pos;
                pos += sizes[i];
                if (sizes[i] > max_size)
                        max_size = sizes[i];
        }
        for (i = 0; i < key_count; i++) {
                koffsets[i] = pos;
                pos += ksizes[i];
                if (ksizes[i] > max_size)
                        max_size = ksizes[i];
        }

        plugin->frame_bytes = (size_t) plugin->frame_w * plugin->frame_h * 4;
        plugin->delta_buf_cap = plugin->frame_bytes + 4096;
        plugin->frame_argb = malloc (plugin->frame_bytes);
        plugin->comp_buf = malloc (max_size ? max_size : 1);
        plugin->delta_buf = malloc (plugin->delta_buf_cap);
        if (!plugin->frame_argb || !plugin->comp_buf || !plugin->delta_buf)
                goto fail;

        plugin->comp_sizes = sizes;
        plugin->comp_offsets = offsets;
        plugin->key_sizes = ksizes;
        plugin->key_offsets = koffsets;
        plugin->max_comp_size = max_size;
        return true;

fail:
        free (sizes);
        free (offsets);
        free (ksizes);
        free (koffsets);
        if (plugin->frames_fp) {
                fclose (plugin->frames_fp);
                plugin->frames_fp = NULL;
        }
        return false;
}

static bool
read_payload (ply_boot_splash_plugin_t *plugin, long long offset, uint32_t comp_size)
{
        if (comp_size == 0 || comp_size > plugin->max_comp_size)
                return false;
        if (fseek (plugin->frames_fp, (long) offset, SEEK_SET) != 0)
                return false;
        return fread (plugin->comp_buf, 1, comp_size, plugin->frames_fp) == comp_size;
}

/* decode a full frame into frame_argb: frame 0 payload or a keyframe payload */
static bool
decode_full_frame (ply_boot_splash_plugin_t *plugin, uint32_t index)
{
        uLongf dest_len = (uLongf) plugin->frame_bytes;
        const uint8_t *zdata;
        uLong zlen;
        uint32_t comp_size;
        long long offset;

        if (plugin->container_version == 1) {
                comp_size = plugin->comp_sizes[index];
                offset = plugin->comp_offsets[index];
                if (!read_payload (plugin, offset, comp_size))
                        return false;
                zdata = plugin->comp_buf;
                zlen = (uLong) comp_size;
        } else if (index == 0) {
                comp_size = plugin->comp_sizes[0];
                offset = plugin->comp_offsets[0];
                if (!read_payload (plugin, offset, comp_size) || comp_size < 2 || plugin->comp_buf[0] != 0)
                        return false;
                zdata = plugin->comp_buf + 1;
                zlen = (uLong) (comp_size - 1);
        } else {
                uint32_t k = index / plugin->keyframe_every;
                if (k == 0 || k > (plugin->frame_count - 1) / plugin->keyframe_every)
                        return false;
                comp_size = plugin->key_sizes[k - 1];
                offset = plugin->key_offsets[k - 1];
                if (!read_payload (plugin, offset, comp_size) || comp_size < 2 || plugin->comp_buf[0] != 0)
                        return false;
                zdata = plugin->comp_buf + 1;
                zlen = (uLong) (comp_size - 1);
        }
        if (uncompress ((Bytef *) plugin->frame_argb, &dest_len, zdata, zlen) != Z_OK)
                return false;
        return dest_len == (uLongf) plugin->frame_bytes;
}

/* apply the sparse delta stored in frame payload `index` to frame_argb */
static bool
apply_delta_frame (ply_boot_splash_plugin_t *plugin, uint32_t index)
{
        uint32_t comp_size = plugin->comp_sizes[index];
        uLongf dest_len = (uLongf) plugin->delta_buf_cap;
        const uint8_t *p, *end;
        uint32_t nruns, r;

        if (!read_payload (plugin, plugin->comp_offsets[index], comp_size) ||
            comp_size < 2 || plugin->comp_buf[0] != 1)
                return false;
        if (uncompress ((Bytef *) plugin->delta_buf, &dest_len,
                        plugin->comp_buf + 1, (uLong) (comp_size - 1)) != Z_OK)
                return false;

        p = plugin->delta_buf;
        end = plugin->delta_buf + dest_len;
        if ((size_t) (end - p) < 4)
                return false;
        nruns = read_u32_le (p);
        p += 4;
        for (r = 0; r < nruns; r++) {
                uint32_t start, cnt, k;
                uint32_t *dst;

                if ((size_t) (end - p) < 8)
                        return false;
                start = read_u32_le (p); p += 4;
                cnt = read_u32_le (p); p += 4;
                if ((size_t) (end - p) < (size_t) cnt * 4)
                        return false;
                if ((size_t) start + cnt > plugin->frame_bytes / 4)
                        return false;
                dst = plugin->frame_argb + start;
                for (k = 0; k < cnt; k++) {
                        dst[k] = read_u32_le (p);
                        p += 4;
                }
        }
        return true;
}

static bool
decode_frame (ply_boot_splash_plugin_t *plugin, uint32_t index)
{
        uint32_t base, j;

        if (!plugin->frames_fp || index >= plugin->frame_count)
                return false;
        if (plugin->have_frame && plugin->cur_frame == index)
                return true;

        if (plugin->container_version == 1) {
                if (!decode_full_frame (plugin, index))
                        return false;
                plugin->cur_frame = index;
                plugin->have_frame = true;
                return true;
        }

        /* fast path: advance forward incrementally with tiny deltas */
        if (plugin->have_frame && index > plugin->cur_frame &&
            index - plugin->cur_frame <= MAX_DELTA_CHAIN) {
                bool ok = true;
                for (j = plugin->cur_frame + 1; j <= index; j++) {
                        if (!apply_delta_frame (plugin, j)) {
                                ok = false;
                                break;
                        }
                }
                if (ok) {
                        plugin->cur_frame = index;
                        return true;
                }
                plugin->have_frame = false;
        }

        /* random seek: nearest keyframe (or frame 0) then deltas */
        base = (index / plugin->keyframe_every) * plugin->keyframe_every;
        if (base > index)
                base = index;
        if (!decode_full_frame (plugin, base))
                return false;
        plugin->cur_frame = base;
        plugin->have_frame = true;
        for (j = base + 1; j <= index; j++) {
                if (!apply_delta_frame (plugin, j))
                        return false;
                plugin->cur_frame = j;
        }
        return true;
}


/* =========================================================================
 * background wallpaper
 * ========================================================================= */

static ply_pixel_buffer_t *
load_wallpaper (const char *path, unsigned long w, unsigned long h)
{
        ply_pixel_buffer_t *buffer;
        uint32_t *dst;
        cairo_surface_t *img, *surf;
        cairo_t *cr;
        int iw, ih;
        double scale;

        buffer = ply_pixel_buffer_new (w, h);
        if (!buffer)
                return NULL;
        dst = ply_pixel_buffer_get_argb32_data (buffer);

        img = cairo_image_surface_create_from_png (path);
        if (cairo_surface_status (img) != CAIRO_STATUS_SUCCESS || !dst) {
                cairo_surface_destroy (img);
                /* fallback: dark gradient-free solid */
                ply_pixel_buffer_fill_with_hex_color (buffer, NULL, 0x0d1117);
                ply_pixel_buffer_set_opaque (buffer, true);
                return buffer;
        }

        iw = cairo_image_surface_get_width (img);
        ih = cairo_image_surface_get_height (img);
        surf = cairo_image_surface_create_for_data ((unsigned char *) dst,
                                                    CAIRO_FORMAT_ARGB32,
                                                    (int) w, (int) h, (int) (w * 4));
        cr = cairo_create (surf);
        cairo_set_source_rgb (cr, 0.05, 0.06, 0.08);
        cairo_paint (cr);

        /* cover: scale up to fill, centre crop */
        scale = fmax ((double) w / iw, (double) h / ih);
        cairo_translate (cr, ((double) w - iw * scale) / 2.0, ((double) h - ih * scale) / 2.0);
        cairo_scale (cr, scale, scale);
        cairo_set_source_surface (cr, img, 0, 0);
        cairo_pattern_set_filter (cairo_get_source (cr), CAIRO_FILTER_GOOD);
        cairo_paint (cr);

        cairo_destroy (cr);
        cairo_surface_flush (surf);
        cairo_surface_destroy (surf);
        cairo_surface_destroy (img);

        ply_pixel_buffer_set_opaque (buffer, true);
        return buffer;
}


/* =========================================================================
 * views / drawing
 * ========================================================================= */

static void
rescale_overlay (view_t *view, const uint32_t *src, uint32_t sw, uint32_t sh,
                 uint32_t *dst, uint32_t dw, uint32_t dh)
{
        uint32_t x, y;

        for (y = 0; y < dh; y++) {
                double fy = ((double) y + 0.5) * sh / dh - 0.5;
                int y0 = (int) floor (fy);
                double wy = fy - y0;
                int y1 = y0 + 1;
                if (y0 < 0) y0 = 0;
                if (y1 >= (int) sh) y1 = (int) sh - 1;
                if (y0 >= (int) sh) y0 = (int) sh - 1;

                for (x = 0; x < dw; x++) {
                        double fx = ((double) x + 0.5) * sw / dw - 0.5;
                        int x0 = (int) floor (fx);
                        double wx = fx - x0;
                        int x1 = x0 + 1;
                        uint32_t p00, p10, p01, p11, out;
                        int shift;

                        if (x0 < 0) x0 = 0;
                        if (x1 >= (int) sw) x1 = (int) sw - 1;
                        if (x0 >= (int) sw) x0 = (int) sw - 1;

                        p00 = src[(size_t) y0 * sw + x0];
                        p10 = src[(size_t) y0 * sw + x1];
                        p01 = src[(size_t) y1 * sw + x0];
                        p11 = src[(size_t) y1 * sw + x1];
                        out = 0;
                        for (shift = 0; shift <= 24; shift += 8) {
                                double c;
                                c = ((p00 >> shift) & 0xff) * (1 - wx) * (1 - wy)
                                  + ((p10 >> shift) & 0xff) * wx * (1 - wy)
                                  + ((p01 >> shift) & 0xff) * (1 - wx) * wy
                                  + ((p11 >> shift) & 0xff) * wx * wy;
                                out |= ((uint32_t) (c + 0.5) & 0xff) << shift;
                        }
                        dst[(size_t) y * dw + x] = out;
                }
        }
}

static void
get_overlay_rect (view_t *view, ply_boot_splash_plugin_t *plugin,
                  long *ox, long *oy, unsigned long *dw, unsigned long *dh)
{
        double scale = (double) view->width / (double) plugin->design_w;
        unsigned long w, h;

        if (scale <= 0.0)
                scale = 1.0;
        w = (unsigned long) lround (plugin->frame_w * scale);
        h = (unsigned long) lround (plugin->frame_h * scale);
        if (w < 1) w = 1;
        if (h < 1) h = 1;
        *dw = w;
        *dh = h;
        *ox = ((long) view->width - (long) w) / 2;
        *oy = (long) lround ((double) view->height * plugin->overlay_valign - (double) h / 2.0);
}

static void
on_draw (void                *user_data,
         ply_pixel_buffer_t  *pixel_buffer,
         int                  x,
         int                  y,
         int                  width,
         int                  height,
         ply_pixel_display_t *display)
{
        view_t *view = user_data;
        ply_boot_splash_plugin_t *plugin = view->plugin;
        ply_rectangle_t clip;
        ply_rectangle_t area;
        unsigned long dw, dh;
        long ox, oy;

        (void) display;

        if (x < 0) { width += x; x = 0; }
        if (y < 0) { height += y; y = 0; }
        if (x + width > (int) view->width)
                width = (int) view->width - x;
        if (y + height > (int) view->height)
                height = (int) view->height - y;
        if (width <= 0 || height <= 0)
                return;

        clip.x = x;
        clip.y = y;
        clip.width = (unsigned long) width;
        clip.height = (unsigned long) height;
        ply_pixel_buffer_push_clip_area (pixel_buffer, &clip);

        if (view->background)
                ply_pixel_buffer_fill_with_buffer (pixel_buffer, view->background, 0, 0);

        if (!plugin->have_frame || !plugin->frame_argb) {
                ply_pixel_buffer_pop_clip_area (pixel_buffer);
                return;
        }

        get_overlay_rect (view, plugin, &ox, &oy, &dw, &dh);
        area.x = ox;
        area.y = oy;
        area.width = dw;
        area.height = dh;

        if (dw == plugin->frame_w && dh == plugin->frame_h) {
                ply_pixel_buffer_fill_with_argb32_data (pixel_buffer, &area, plugin->frame_argb);
        } else {
                if (view->scaled_w != dw || view->scaled_h != dh) {
                        free (view->scaled);
                        view->scaled = malloc ((size_t) dw * dh * 4);
                        view->scaled_w = dw;
                        view->scaled_h = dh;
                        view->scaled_valid = false;
                }
                if (view->scaled) {
                        if (!view->scaled_valid || view->scaled_frame != plugin->cur_frame) {
                                rescale_overlay (view, plugin->frame_argb, plugin->frame_w, plugin->frame_h,
                                                 view->scaled, (uint32_t) dw, (uint32_t) dh);
                                view->scaled_frame = plugin->cur_frame;
                                view->scaled_valid = true;
                        }
                        ply_pixel_buffer_fill_with_argb32_data (pixel_buffer, &area, view->scaled);
                }
        }
        ply_pixel_buffer_pop_clip_area (pixel_buffer);
}

static void
redraw_views (ply_boot_splash_plugin_t *plugin)
{
        view_t *view;

        for (view = plugin->views; view; view = view->next) {
                ply_pixel_display_draw_area (view->display, 0, 0,
                                             (int) view->width, (int) view->height);
        }
}

/* fast path: only the overlay rectangle is dirty after a frame change */
static void
redraw_overlay_area (ply_boot_splash_plugin_t *plugin)
{
        view_t *view;

        for (view = plugin->views; view; view = view->next) {
                long ox, oy;
                unsigned long dw, dh;
                get_overlay_rect (view, plugin, &ox, &oy, &dw, &dh);
                ply_pixel_display_draw_area (view->display, (int) ox, (int) oy,
                                             (int) dw, (int) dh);
        }
}

static view_t *
view_new (ply_boot_splash_plugin_t *plugin, ply_pixel_display_t *display)
{
        view_t *view = calloc (1, sizeof (view_t));
        if (!view)
                return NULL;
        view->plugin = plugin;
        view->display = display;
        view->width = ply_pixel_display_get_width (display);
        view->height = ply_pixel_display_get_height (display);
        view->background = load_wallpaper (plugin->wallpaper_path, view->width, view->height);
        view->scaled_frame = UINT32_MAX;
        return view;
}

static void
view_free (view_t *view)
{
        if (!view)
                return;
        if (view->background)
                ply_pixel_buffer_free (view->background);
        free (view->scaled);
        free (view);
}

static void
add_pixel_display (ply_boot_splash_plugin_t *plugin,
                   ply_pixel_display_t      *display)
{
        view_t *view = view_new (plugin, display);
        if (!view)
                return;

        ply_pixel_display_set_draw_handler (display,
                                            (ply_pixel_display_draw_handler_t) on_draw,
                                            view);
        view->next = plugin->views;
        plugin->views = view;

        if (plugin->is_visible)
                ply_pixel_display_draw_area (display, 0, 0,
                                             (int) view->width, (int) view->height);
}

static void
remove_pixel_display (ply_boot_splash_plugin_t *plugin,
                      ply_pixel_display_t      *display)
{
        view_t **pp = &plugin->views;
        while (*pp) {
                view_t *v = *pp;
                if (v->display == display) {
                        ply_pixel_display_set_draw_handler (display, NULL, NULL);
                        *pp = v->next;
                        view_free (v);
                        return;
                }
                pp = &v->next;
        }
}


/* =========================================================================
 * animation timer & progress smoothing
 * ========================================================================= */

static void
stop_timer (ply_boot_splash_plugin_t *plugin)
{
        if (plugin->timer_armed && plugin->loop) {
                ply_event_loop_stop_watching_for_timeout (plugin->loop,
                                                          (ply_event_loop_timeout_handler_t) on_tick,
                                                          plugin);
                plugin->timer_armed = false;
        }
}

static void
arm_timer (ply_boot_splash_plugin_t *plugin)
{
        if (!plugin->timer_armed && plugin->loop && plugin->is_visible) {
                ply_event_loop_watch_for_timeout (plugin->loop, plugin->tick_period,
                                                  (ply_event_loop_timeout_handler_t) on_tick,
                                                  plugin);
                plugin->timer_armed = true;
        }
}

static void
update_frame_for_display (ply_boot_splash_plugin_t *plugin)
{
        uint32_t frame;
        uint32_t last = plugin->frame_count > 0 ? plugin->frame_count - 1 : 0;

        frame = (uint32_t) lround (plugin->displayed * (double) last);
        if (frame > last)
                frame = last;
        if (!plugin->have_frame || frame != plugin->cur_frame) {
                if (decode_frame (plugin, frame)) {
                        redraw_overlay_area (plugin);
                }
        }
}

static void
finish_idle (ply_boot_splash_plugin_t *plugin)
{
        plugin->displayed = 1.0;
        plugin->target = 1.0;
        update_frame_for_display (plugin);
        plugin->is_idle = true;
        stop_timer (plugin);
        if (plugin->idle_trigger) {
                ply_trigger_t *t = plugin->idle_trigger;
                plugin->idle_trigger = NULL;
                ply_trigger_pull (t, NULL);
        }
}

static void
on_tick (void *user_data, ply_event_loop_t *loop)
{
        ply_boot_splash_plugin_t *plugin = user_data;
        double now, dt, tau, k;
        double tick_start = ply_get_timestamp ();
        double elapsed, wait;

        (void) loop;
        plugin->timer_armed = false;
        if (!plugin->is_visible || plugin->is_idle)
                return;

        now = ply_get_timestamp ();
        dt = now - plugin->last_tick;
        plugin->last_tick = now;
        if (dt < 0.001)
                dt = 0.001;
        if (dt > 0.1)
                dt = 0.1;

        if (plugin->idle_requested) {
                tau = plugin->settle_tau;
                if (plugin->target < 1.0)
                        plugin->target = 1.0;
                if (now >= plugin->deadline)
                        plugin->displayed = 1.0;
        } else {
                tau = plugin->smooth_tau;
        }

        if (plugin->displayed < plugin->target) {
                k = 1.0 - exp (-dt / tau);
                plugin->displayed += (plugin->target - plugin->displayed) * k;
                if (plugin->target - plugin->displayed < 0.0008)
                        plugin->displayed = plugin->target;
                if (plugin->displayed > plugin->target)
                        plugin->displayed = plugin->target;
                update_frame_for_display (plugin);
        }

        if (plugin->idle_requested && plugin->displayed >= 1.0 - 1e-6) {
                finish_idle (plugin);
                return;
        }
        /* compensate for work done this tick so the cadence stays steady */
        elapsed = ply_get_timestamp () - tick_start;
        wait = plugin->tick_period - elapsed;
        if (wait < 0.001)
                wait = 0.001;
        if (!plugin->timer_armed && plugin->loop && plugin->is_visible) {
                ply_event_loop_watch_for_timeout (plugin->loop, wait,
                                                  (ply_event_loop_timeout_handler_t) on_tick,
                                                  plugin);
                plugin->timer_armed = true;
        }
}

static void
on_boot_progress (ply_boot_splash_plugin_t *plugin,
                  double                    duration,
                  double                    fraction_done)
{
        (void) duration;

        if (plugin->mode != PLY_BOOT_SPLASH_MODE_BOOT_UP) {
                /* shutdown/upgrade modes: simply show the finished word */
                plugin->target = 1.0;
                plugin->displayed = 1.0;
                update_frame_for_display (plugin);
                return;
        }
        if (plugin->idle_requested || plugin->is_idle)
                return;
        if (!(fraction_done >= 0.0))
                fraction_done = 0.0;
        if (fraction_done > 1.0)
                fraction_done = 1.0;
        if (fraction_done > plugin->target)
                plugin->target = fraction_done;
        arm_timer (plugin);
}

static void
become_idle (ply_boot_splash_plugin_t *plugin,
             ply_trigger_t            *idle_trigger)
{
        if (plugin->is_idle) {
                ply_trigger_pull (idle_trigger, NULL);
                return;
        }
        plugin->idle_trigger = idle_trigger;
        plugin->idle_requested = true;
        plugin->target = 1.0;
        plugin->deadline = ply_get_timestamp () + 0.9;
        if (plugin->displayed >= 1.0 - 1e-6 || plugin->frame_count <= 1) {
                finish_idle (plugin);
                return;
        }
        plugin->last_tick = ply_get_timestamp ();
        arm_timer (plugin);
}


/* =========================================================================
 * plugin lifecycle
 * ========================================================================= */

static void
detach_from_event_loop (ply_boot_splash_plugin_t *plugin)
{
        stop_timer (plugin);
        if (plugin->loop) {
                ply_event_loop_stop_watching_for_exit (plugin->loop,
                                                       (ply_event_loop_exit_handler_t) detach_from_event_loop,
                                                       plugin);
        }
        plugin->loop = NULL;
}

static bool
show_splash_screen (ply_boot_splash_plugin_t *plugin,
                    ply_event_loop_t         *loop,
                    ply_buffer_t             *boot_buffer,
                    ply_boot_splash_mode_t    mode)
{
        (void) boot_buffer;

        plugin->loop = loop;
        plugin->mode = mode;
        plugin->target = 0.0;
        plugin->displayed = 0.0;
        plugin->cur_frame = UINT32_MAX;
        plugin->have_frame = false;
        plugin->last_tick = ply_get_timestamp ();
        plugin->is_visible = true;

        if (load_frames (plugin)) {
                decode_frame (plugin, 0);
        }

        ply_event_loop_watch_for_exit (loop, (ply_event_loop_exit_handler_t)
                                       detach_from_event_loop, plugin);
        redraw_views (plugin);
        arm_timer (plugin);
        return true;
}

static void
hide_splash_screen (ply_boot_splash_plugin_t *plugin,
                    ply_event_loop_t         *loop)
{
        (void) loop;
        if (!plugin->is_visible)
                return;
        detach_from_event_loop (plugin);
        plugin->is_visible = false;
}

static void
on_root_mounted (ply_boot_splash_plugin_t *plugin)
{
        (void) plugin;
}

static void
update_status (ply_boot_splash_plugin_t *plugin, const char *status)
{
        (void) plugin; (void) status;
}

static void
system_update (ply_boot_splash_plugin_t *plugin, int progress)
{
        (void) plugin; (void) progress;
}

static void
on_boot_output (ply_boot_splash_plugin_t *plugin, const char *output, size_t size)
{
        (void) plugin; (void) output; (void) size;
}

static void
display_message (ply_boot_splash_plugin_t *plugin, const char *message)
{
        (void) plugin; (void) message;
}

static void
hide_message (ply_boot_splash_plugin_t *plugin, const char *message)
{
        (void) plugin; (void) message;
}

static void
display_normal (ply_boot_splash_plugin_t *plugin)
{
        (void) plugin;
}

static void
display_password (ply_boot_splash_plugin_t *plugin, const char *prompt, int bullets)
{
        (void) plugin; (void) prompt; (void) bullets;
}

static void
display_question (ply_boot_splash_plugin_t *plugin, const char *prompt, const char *entry_text)
{
        (void) plugin; (void) prompt; (void) entry_text;
}

static void
display_prompt (ply_boot_splash_plugin_t *plugin, const char *prompt,
                const char *entry_text, bool is_secret)
{
        (void) plugin; (void) prompt; (void) entry_text; (void) is_secret;
}

static bool
validate_input (ply_boot_splash_plugin_t *plugin, const char *entry_text, const char *add_text)
{
        (void) plugin; (void) entry_text; (void) add_text;
        return true;
}

static void
display_password_clear_text (ply_boot_splash_plugin_t *plugin, const char *prompt,
                             const char *entry_text)
{
        (void) plugin; (void) prompt; (void) entry_text;
}

static void
set_keyboard (ply_boot_splash_plugin_t *plugin, ply_keyboard_t *keyboard)
{
        (void) plugin; (void) keyboard;
}

static void
unset_keyboard (ply_boot_splash_plugin_t *plugin, ply_keyboard_t *keyboard)
{
        (void) plugin; (void) keyboard;
}

static void
add_text_display (ply_boot_splash_plugin_t *plugin, ply_text_display_t *display)
{
        (void) plugin; (void) display;
}

static void
remove_text_display (ply_boot_splash_plugin_t *plugin, ply_text_display_t *display)
{
        (void) plugin; (void) display;
}

static void
destroy_plugin (ply_boot_splash_plugin_t *plugin)
{
        view_t *view, *next;

        if (!plugin)
                return;
        stop_timer (plugin);
        if (plugin->loop) {
                ply_event_loop_stop_watching_for_exit (plugin->loop,
                                                       (ply_event_loop_exit_handler_t) detach_from_event_loop,
                                                       plugin);
                plugin->loop = NULL;
        }
        for (view = plugin->views; view; view = next) {
                next = view->next;
                view_free (view);
        }
        if (plugin->frames_fp)
                fclose (plugin->frames_fp);
        free (plugin->frame_argb);
        free (plugin->comp_buf);
        free (plugin->delta_buf);
        free (plugin->comp_sizes);
        free (plugin->comp_offsets);
        free (plugin->key_sizes);
        free (plugin->key_offsets);
        free (plugin->image_dir);
        free (plugin->wallpaper_path);
        free (plugin->frames_path);
        free (plugin);
}

static ply_boot_splash_plugin_t *
create_plugin (ply_key_file_t *key_file)
{
        ply_boot_splash_plugin_t *plugin = calloc (1, sizeof (ply_boot_splash_plugin_t));
        const char *dir = DEFAULT_IMAGE_DIR;
        char *value;

        if (!plugin)
                return NULL;

        plugin->smooth_tau = 0.22;
        plugin->tick_period = 0.016;
        plugin->settle_tau = 0.075;
        plugin->overlay_valign = 0.492;
        plugin->cur_frame = UINT32_MAX;

        if (key_file) {
                value = ply_key_file_get_value (key_file, "hello-plymouth", "ImageDir");
                if (value && value[0]) {
                        free (plugin->image_dir);
                        plugin->image_dir = value;
                        dir = value;
                }
                plugin->smooth_tau = ply_key_file_get_double (key_file, "hello-plymouth",
                                                              "SmoothTau", plugin->smooth_tau);
                plugin->tick_period = ply_key_file_get_double (key_file, "hello-plymouth",
                                                               "TickMs", plugin->tick_period * 1000.0) / 1000.0;
                plugin->settle_tau = ply_key_file_get_double (key_file, "hello-plymouth",
                                                              "SettleTau", plugin->settle_tau);
                plugin->overlay_valign = ply_key_file_get_double (key_file, "hello-plymouth",
                                                                  "VerticalAlign", plugin->overlay_valign);
                value = ply_key_file_get_value (key_file, "hello-plymouth", "Frames");
                if (value && value[0]) {
                        plugin->frames_path = value;
                }
                value = ply_key_file_get_value (key_file, "hello-plymouth", "Wallpaper");
                if (value && value[0]) {
                        plugin->wallpaper_path = value;
                }
        }
        if (!plugin->image_dir)
                plugin->image_dir = strdup (dir);
        if (plugin->smooth_tau <= 0.0)
                plugin->smooth_tau = 0.22;
        if (plugin->settle_tau <= 0.0)
                plugin->settle_tau = 0.075;
        if (plugin->smooth_tau > 5.0)
                plugin->smooth_tau = 5.0;
        if (plugin->tick_period < 0.008)
                plugin->tick_period = 0.008;
        if (plugin->tick_period > 0.1)
                plugin->tick_period = 0.1;
        if (plugin->overlay_valign < 0.0 || plugin->overlay_valign > 1.0)
                plugin->overlay_valign = 0.492;

        if (!plugin->frames_path) {
                if (asprintf (&plugin->frames_path, "%s/frames.bin", plugin->image_dir) < 0)
                        plugin->frames_path = NULL;
        }
        if (!plugin->wallpaper_path) {
                if (asprintf (&plugin->wallpaper_path, "%s/wallpaper.png", plugin->image_dir) < 0)
                        plugin->wallpaper_path = NULL;
        }

        ply_trace ("hello-plymouth: image_dir=%s tau=%.3f", plugin->image_dir, plugin->smooth_tau);
        return plugin;
}

ply_boot_splash_plugin_interface_t *
ply_boot_splash_plugin_get_interface (void)
{
        static ply_boot_splash_plugin_interface_t plugin_interface =
        {
                .create_plugin                   = create_plugin,
                .destroy_plugin                  = destroy_plugin,
                .set_keyboard                    = set_keyboard,
                .unset_keyboard                  = unset_keyboard,
                .add_pixel_display               = add_pixel_display,
                .remove_pixel_display            = remove_pixel_display,
                .add_text_display                = add_text_display,
                .remove_text_display             = remove_text_display,
                .show_splash_screen              = show_splash_screen,
                .system_update                   = system_update,
                .update_status                   = update_status,
                .on_boot_output                  = on_boot_output,
                .on_boot_progress                = on_boot_progress,
                .on_root_mounted                 = on_root_mounted,
                .hide_splash_screen              = hide_splash_screen,
                .display_message                 = display_message,
                .hide_message                    = hide_message,
                .display_normal                  = display_normal,
                .display_password                = display_password,
                .display_question                = display_question,
                .become_idle                     = become_idle,
                .display_prompt                  = display_prompt,
                .validate_input                  = validate_input,
                .display_password_clear_text     = display_password_clear_text,
        };

        return &plugin_interface;
}
