#include <stdint.h>
#include <string.h>
#include <cairo.h>
#include <librsvg/rsvg.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    GError *error = NULL;
    RsvgHandle *handle = rsvg_handle_new_from_file(argv[1], &error);
    if (!handle) { g_clear_error(&error); return 3; }
    cairo_surface_t *image = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 32, 32);
    cairo_t *context = cairo_create(image);
    RsvgRectangle box = {0, 0, 32, 32};
    gboolean ok = rsvg_handle_render_document(handle, context, &box, &error);
    cairo_surface_flush(image);
    uint32_t center = 0;
    unsigned char *data = cairo_image_surface_get_data(image);
    if (data) memcpy(&center, data + 16*cairo_image_surface_get_stride(image) + 16*4, sizeof center);
    int status = ok && cairo_status(context) == CAIRO_STATUS_SUCCESS && center == UINT32_C(0xff0000ff) ? 0 : 4;
    if (error) g_clear_error(&error);
    cairo_destroy(context);
    cairo_surface_destroy(image);
    g_object_unref(handle);
    return status;
}
