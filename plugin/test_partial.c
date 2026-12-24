/* Verify partial overlay redraw produces the same pixels as a full redraw. */
#include <stdio.h>
#include <string.h>
#include "hello-plymouth.c"

int main(int argc, char **argv)
{
    const char *theme = argc > 1 ? argv[1] : "../build/testtheme2/hello-plymouth.plymouth";
    ply_key_file_t *kf = ply_key_file_new(theme);
    ply_key_file_load(kf);
    ply_boot_splash_plugin_t *p = create_plugin(kf);
    view_t view;
    memset(&view, 0, sizeof(view));
    view.plugin = p;
    view.width = 2560;
    view.height = 1600;
    view.scaled_frame = UINT32_MAX;
    view.background = load_wallpaper(p->wallpaper_path, view.width, view.height);
    ply_pixel_buffer_t *a = ply_pixel_buffer_new(view.width, view.height);
    ply_pixel_buffer_t *b = ply_pixel_buffer_new(view.width, view.height);
    p->mode = PLY_BOOT_SPLASH_MODE_BOOT_UP;
    load_frames(p);
    p->have_frame = false;
    p->cur_frame = UINT32_MAX;
    decode_frame(p, 0);
    on_draw(&view, a, 0, 0, (int) view.width, (int) view.height, NULL);

    decode_frame(p, 30);
    long ox, oy; unsigned long dw, dh;
    get_overlay_rect(&view, p, &ox, &oy, &dw, &dh);
    on_draw(&view, a, (int) ox, (int) oy, (int) dw, (int) dh, NULL);

    on_draw(&view, b, 0, 0, (int) view.width, (int) view.height, NULL);

    size_t bytes = (size_t) view.width * view.height * 4;
    int eq = memcmp(ply_pixel_buffer_get_argb32_data(a), ply_pixel_buffer_get_argb32_data(b), bytes) == 0;
    printf("partial redraw == full redraw: %s\n", eq ? "OK" : "MISMATCH");
    return eq ? 0 : 1;
}
