#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <cairo.h>
#include <librsvg/rsvg.h>

/* Only fixed labels go to stdout; the CI runner filters them again. */
static void mark(const char *stage) {
    printf("BASE2_SVG_NATIVE_STAGE %s\n", stage);
    fflush(stdout);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (strcmp(argv[1], "--cairo-only") == 0) {
        mark("cairo_only_started");
        cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 32, 32);
        cairo_t *paint = cairo_create(surface);
        cairo_set_source_rgb(paint, 0, 0, 1);
        cairo_paint(paint);
        cairo_surface_flush(surface);
        uint32_t pixel = 0;
        unsigned char *bytes = cairo_image_surface_get_data(surface);
        if (bytes) memcpy(&pixel, bytes, sizeof pixel);
        int result = cairo_status(paint) == CAIRO_STATUS_SUCCESS && pixel == UINT32_C(0xff0000ff) ? 0 : 5;
        cairo_destroy(paint);
        cairo_surface_destroy(surface);
        mark("cairo_only_finished");
        return result;
    }
    mark("svg_open_started");
    GError *error = NULL;
    RsvgHandle *handle = rsvg_handle_new_from_file(argv[1], &error);
    if (!handle) { g_clear_error(&error); return 3; }
    mark("svg_open_finished");
    mark("cairo_create_started");
    cairo_surface_t *image = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 32, 32);
    cairo_t *context = cairo_create(image);
    RsvgRectangle box = {0, 0, 32, 32};
    mark("cairo_create_finished");
    mark("svg_render_started");
    gboolean ok = rsvg_handle_render_document(handle, context, &box, &error);
    mark("svg_render_finished");
    mark("pixel_check_started");
    cairo_surface_flush(image);
    uint32_t center = 0;
    unsigned char *data = cairo_image_surface_get_data(image);
    if (data) memcpy(&center, data + 16*cairo_image_surface_get_stride(image) + 16*4, sizeof center);
    int status = ok && cairo_status(context) == CAIRO_STATUS_SUCCESS && center == UINT32_C(0xff0000ff) ? 0 : 4;
    mark("pixel_check_finished");
    mark("cleanup_started");
    if (error) g_clear_error(&error);
    cairo_destroy(context);
    cairo_surface_destroy(image);
    g_object_unref(handle);
    mark("cleanup_finished");
    return status;
}
