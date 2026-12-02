#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <cairo.h>
#include <gio/gio.h>
#include <librsvg/rsvg.h>

/* Only fixed labels go to stdout; the CI runner filters them again. */
static void mark(const char *stage) {
    printf("BASE2_SVG_NATIVE_STAGE %s\n", stage);
    fflush(stdout);
}

#ifdef BASE2_XML_BOUNDARY
#include <libxml/parser.h>
extern void __real_xmlInitParser(void);
void __wrap_xmlInitParser(void) {
    mark("xml_init_started");
    __real_xmlInitParser();
    mark("xml_init_finished");
}
extern xmlParserCtxtPtr __real_xmlCreateIOParserCtxt(xmlSAXHandlerPtr, void *,
    xmlInputReadCallback, xmlInputCloseCallback, void *, xmlCharEncoding);
xmlParserCtxtPtr __wrap_xmlCreateIOParserCtxt(xmlSAXHandlerPtr sax, void *user,
    xmlInputReadCallback read_cb, xmlInputCloseCallback close_cb, void *input, xmlCharEncoding enc) {
    mark("xml_context_started");
    xmlParserCtxtPtr p = __real_xmlCreateIOParserCtxt(sax, user, read_cb, close_cb, input, enc);
    mark("xml_context_finished");
    return p;
}
extern int __real_xmlParseDocument(xmlParserCtxtPtr);
int __wrap_xmlParseDocument(xmlParserCtxtPtr context) {
    mark("xml_parse_started");
    int result = __real_xmlParseDocument(context);
    mark("xml_parse_finished");
    return result;
}
#endif

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (strcmp(argv[1], "--gio-only") == 0) {
        const char bytes[] = "base2";
        char observed[sizeof bytes] = {0};
        mark("gio_create_started");
        GInputStream *stream = g_memory_input_stream_new_from_data(bytes, sizeof bytes, NULL);
        if (!stream) return 6;
        mark("gio_create_finished");
        mark("gio_read_started");
        gssize count = g_input_stream_read(stream, observed, sizeof observed, NULL, NULL);
        mark("gio_read_finished");
        g_object_unref(stream);
        return count == (gssize)sizeof bytes && memcmp(bytes, observed, sizeof bytes) == 0 ? 0 : 7;
    }
    if (strcmp(argv[1], "--rsvg-type-only") == 0) {
        mark("rsvg_type_started");
        GType type = rsvg_handle_get_type();
        mark("rsvg_type_finished");
        return type != G_TYPE_INVALID ? 0 : 8;
    }
    if (strcmp(argv[1], "--rsvg-empty-only") == 0) {
        mark("rsvg_empty_started");
        RsvgHandle *empty = rsvg_handle_new();
        if (!empty) return 9;
        mark("rsvg_empty_finished");
        mark("rsvg_empty_cleanup_started");
        g_object_unref(empty);
        mark("rsvg_empty_cleanup_finished");
        return 0;
    }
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
