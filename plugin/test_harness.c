/*
 * test_harness.c - offline validation for the hello-plymouth plugin logic.
 *
 * Includes the plugin source directly to reach its static helpers, then
 * simulates jumpy Plymouth boot-progress callbacks against a real
 * ply_pixel_buffer, saves screenshots and measures decode / blend times.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "hello-plymouth.c"

static void
sleep_ms (int ms)
{
        struct timespec ts = { ms / 1000, (long) (ms % 1000) * 1000000L };
        nanosleep (&ts, NULL);
}

static void
save_png (ply_pixel_buffer_t *buf, unsigned long w, unsigned long h, const char *path)
{
        cairo_surface_t *s;

        s = cairo_image_surface_create_for_data ((unsigned char *) ply_pixel_buffer_get_argb32_data (buf),
                                                 CAIRO_FORMAT_ARGB32, (int) w, (int) h, (int) (w * 4));
        cairo_surface_write_to_png (s, path);
        cairo_surface_destroy (s);
        printf ("saved %s\n", path);
}

static bool
trigger_fired (void *data, ply_trigger_t *t)
{
        (void) t;
        *(bool *) data = true;
        return true;
}

int
main (int argc, char **argv)
{
        const char *theme_file = argc > 1 ? argv[1] : "../build/testtheme/hello-plymouth.plymouth";
        const char *outdir = argc > 2 ? argv[2] : "../build/harness";
        ply_key_file_t *kf;
        ply_boot_splash_plugin_t *p;
        view_t view;
        ply_pixel_buffer_t *screen;
        bool fired = false;
        ply_trigger_t *trig = NULL;
        double t0, t, next_event = 0.0;
        uint32_t last_drawn = UINT32_MAX;
        int step = 0;

        kf = ply_key_file_new (theme_file);
        if (!ply_key_file_load (kf)) {
                fprintf (stderr, "cannot load %s\n", theme_file);
                return 1;
        }
        p = create_plugin (kf);
        if (!p) {
                fprintf (stderr, "create_plugin failed\n");
                return 1;
        }
        printf ("plugin: dir=%s tau=%.3f frames=%s\n", p->image_dir, p->smooth_tau, p->frames_path);

        memset (&view, 0, sizeof (view));
        view.plugin = p;
        view.width = 2560;
        view.height = 1600;
        view.scaled_frame = UINT32_MAX;
        view.background = load_wallpaper (p->wallpaper_path, view.width, view.height);
        if (!view.background) {
                fprintf (stderr, "wallpaper load failed\n");
                return 1;
        }
        screen = ply_pixel_buffer_new (view.width, view.height);

        p->loop = NULL;
        p->mode = PLY_BOOT_SPLASH_MODE_BOOT_UP;
        p->is_visible = true;
        if (!load_frames (p)) {
                fprintf (stderr, "load_frames failed\n");
                return 1;
        }
        printf ("container: v%d %ux%u frames=%u design=%ux%u keyframe_every=%u bytes/frame=%zu\n",
                p->container_version, p->frame_w, p->frame_h, p->frame_count,
                p->design_w, p->design_h, p->keyframe_every, p->frame_bytes);

        /* --- correctness digests for a few decoded frames --- */
        {
                uint32_t idxs[] = { 0, 1, 5, 11, 12, 13, 60, 120 };
                unsigned k;
                uint32_t last = UINT32_MAX;
                for (k = 0; k < sizeof (idxs) / sizeof (idxs[0]); k++) {
                        p->have_frame = false;
                        p->cur_frame = UINT32_MAX;
                        if (!decode_frame (p, idxs[k])) { printf ("decode %u failed\n", idxs[k]); return 1; }
                        (void) last;
                        printf ("CRC frame %3u: %08x\n", idxs[k],
                                (unsigned) crc32 (0L, (const Bytef *) p->frame_argb, (uInt) p->frame_bytes));
                }
        }

        /* --- decode timing: sequential playback (deltas) --- */
        {
                int i;
                double a, total;
                p->have_frame = false;
                p->cur_frame = UINT32_MAX;
                decode_frame (p, 0);
                a = ply_get_timestamp ();
                for (i = 1; i < 121; i++) {
                        decode_frame (p, (uint32_t) i);
                }
                total = (ply_get_timestamp () - a) * 1000;
                printf ("sequential decode 120 frames: total %.2f ms (avg %.3f ms/frame)\n",
                        total, total / 120.0);

                /* single-step delta from mid */
                a = ply_get_timestamp ();
                decode_frame (p, 60);
                printf ("seek to frame 60 (keyframe+delta): %.2f ms\n", (ply_get_timestamp () - a) * 1000);
                a = ply_get_timestamp ();
                decode_frame (p, 61);
                printf ("step 60->61 (delta): %.3f ms\n", (ply_get_timestamp () - a) * 1000);
                a = ply_get_timestamp ();
                decode_frame (p, 64);
                printf ("step 61->64 (3 deltas): %.3f ms\n", (ply_get_timestamp () - a) * 1000);
        }

        /* --- draw timing: full screen vs overlay-only partial redraw --- */
        {
                long ox, oy;
                unsigned long dw, dh;
                double a;
                p->have_frame = false;
                p->cur_frame = UINT32_MAX;
                decode_frame (p, 60);
                a = ply_get_timestamp ();
                on_draw (&view, screen, 0, 0, (int) view.width, (int) view.height, NULL);
                printf ("full-screen draw (initial): %.2f ms\n", (ply_get_timestamp () - a) * 1000);
                get_overlay_rect (&view, p, &ox, &oy, &dw, &dh);
                printf ("overlay rect: %ld,%ld %lux%lu\n", ox, oy, dw, dh);
                a = ply_get_timestamp ();
                on_draw (&view, screen, (int) ox, (int) oy, (int) dw, (int) dh, NULL);
                printf ("partial overlay draw (frame update): %.2f ms\n", (ply_get_timestamp () - a) * 1000);
                decode_frame (p, 61);
                a = ply_get_timestamp ();
                on_draw (&view, screen, (int) ox, (int) oy, (int) dw, (int) dh, NULL);
                printf ("partial overlay draw + already decoded: %.2f ms\n", (ply_get_timestamp () - a) * 1000);
        }

        /* reset decoder state for the simulated boot loop */
        p->have_frame = false;
        p->cur_frame = UINT32_MAX;
        decode_frame (p, 0);

        /* trigger for become_idle */
        trig = ply_trigger_new (&trig);
        ply_trigger_add_handler (trig, (ply_trigger_handler_t) trigger_fired, &fired);

        t0 = ply_get_timestamp ();
        p->last_tick = t0;

        /* jumpy progress events: 0.28 at 0.20s, 0.68 at 1.10s, 0.90 at 2.00s, idle at 2.60s */
        while (1) {
                t = ply_get_timestamp () - t0;
                if (next_event == 0.0 && t >= 0.20) {
                        printf ("[%5.2fs] boot progress jump -> 0.28 (displayed %.3f)\n", t, p->displayed);
                        on_boot_progress (p, 0.0, 0.28);
                        next_event = 1.0;
                } else if (next_event == 1.0 && t >= 1.10) {
                        printf ("[%5.2fs] boot progress jump -> 0.68 (displayed %.3f)\n", t, p->displayed);
                        on_boot_progress (p, 0.0, 0.68);
                        next_event = 2.0;
                        char path[256];
                        snprintf (path, sizeof (path), "%s/shot_a_%.2f.png", outdir, t);
                        save_png (screen, view.width, view.height, path);
                } else if (next_event == 2.0 && t >= 2.00) {
                        printf ("[%5.2fs] boot progress jump -> 0.90 (displayed %.3f)\n", t, p->displayed);
                        on_boot_progress (p, 0.0, 0.90);
                        next_event = 2.6;
                        char path[256];
                        snprintf (path, sizeof (path), "%s/shot_b_%.2f.png", outdir, t);
                        save_png (screen, view.width, view.height, path);
                } else if (next_event == 2.6 && t >= 2.60) {
                        printf ("[%5.2fs] become_idle (displayed %.3f)\n", t, p->displayed);
                        become_idle (p, trig);
                        trig = NULL;
                        next_event = 3.0;
                }

                on_tick (p, NULL);
                step++;

                if (p->have_frame && p->cur_frame != last_drawn) {
                        if (step % 6 == 0 || p->cur_frame > last_drawn + 3)
                                printf ("[%5.2fs] frame %u -> %u (displayed %.3f target %.3f)\n",
                                        t, last_drawn == UINT32_MAX ? 0 : last_drawn, p->cur_frame,
                                        p->displayed, p->target);
                        on_draw (&view, screen, 0, 0, (int) view.width, (int) view.height, NULL);
                        last_drawn = p->cur_frame;
                }
                if (p->is_idle) {
                        printf ("[%5.2fs] idle finished, trigger fired=%d, cur_frame=%u\n",
                                t, fired, p->cur_frame);
                        break;
                }
                if (t > 6.0) {
                        printf ("TIMEOUT waiting for idle (displayed %.3f target %.3f idle_req %d)\n",
                                p->displayed, p->target, p->idle_requested);
                        return 2;
                }
                sleep_ms (8);
        }

        char path[256];
        snprintf (path, sizeof (path), "%s/shot_final.png", outdir);
        save_png (screen, view.width, view.height, path);

        /* scaled-display path (1920x1200) */
        {
                view_t v2;
                memset (&v2, 0, sizeof (v2));
                v2.plugin = p;
                v2.width = 1920;
                v2.height = 1200;
                v2.scaled_frame = UINT32_MAX;
                v2.background = load_wallpaper (p->wallpaper_path, v2.width, v2.height);
                ply_pixel_buffer_t *scr2 = ply_pixel_buffer_new (v2.width, v2.height);
                double a = ply_get_timestamp ();
                on_draw (&v2, scr2, 0, 0, (int) v2.width, (int) v2.height, NULL);
                printf ("scaled 1920x1200 first draw (incl. bilinear rescale): %.2f ms\n",
                        (ply_get_timestamp () - a) * 1000);
                a = ply_get_timestamp ();
                on_draw (&v2, scr2, 0, 0, (int) v2.width, (int) v2.height, NULL);
                printf ("scaled 1920x1200 cached draw: %.2f ms\n",
                        (ply_get_timestamp () - a) * 1000);
                snprintf (path, sizeof (path), "%s/shot_scaled.png", outdir);
                save_png (scr2, v2.width, v2.height, path);
                if (v2.background) ply_pixel_buffer_free (v2.background);
                free (v2.scaled);
                ply_pixel_buffer_free (scr2);
        }

        if (view.background) ply_pixel_buffer_free (view.background);
        free (view.scaled);
        ply_pixel_buffer_free (screen);
        destroy_plugin (p);
        return 0;
}
