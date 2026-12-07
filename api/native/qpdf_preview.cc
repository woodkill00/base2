#include <array>
#include <cstdio>
#include <string_view>
#include <vector>

#include <qpdf/Buffer.hh>
#include <qpdf/QPDF.hh>
#include <qpdf/QPDFPageDocumentHelper.hh>
#include <qpdf/QPDFWriter.hh>

int main(int argc, char** argv)
{
    if (argc == 2 && std::string_view(argv[1]) == "--version") {
        return std::puts(QPDF::QPDFVersion().c_str()) < 0 ? 72 : 0;
    }
    if (argc != 1) {
        return 64;
    }
    constexpr size_t max_bytes = 10 * 1024 * 1024;
    constexpr size_t max_pages = 200;
    try {
        std::vector<char> input;
        std::array<char, 65536> chunk;
        for (;;) {
            auto n = std::fread(chunk.data(), 1, chunk.size(), stdin);
            if (input.size() + n > max_bytes) {
                return 65;
            }
            input.insert(input.end(), chunk.data(), chunk.data() + n);
            if (n < chunk.size()) {
                if (std::ferror(stdin) || !std::feof(stdin)) {
                    return 66;
                }
                break;
            }
        }
        if (input.empty()) {
            return 65;
        }

        QPDF original;
        original.setAttemptRecovery(false);
        original.setSuppressWarnings(true);
        original.processMemoryFile("inspector-input", input.data(), input.size());
        if (original.isEncrypted()) {
            return 67;
        }
        auto pages = QPDFPageDocumentHelper(original).getAllPages();
        if (pages.empty() || pages.size() > max_pages) {
            return 68;
        }

        QPDF sanitized;
        sanitized.emptyPDF();
        sanitized.setSuppressWarnings(true);
        QPDFPageDocumentHelper result(sanitized);
        for (auto& page : pages) {
            auto dictionary = page.getObjectHandle();
            dictionary.removeKey("/Annots");
            dictionary.removeKey("/AA");
            dictionary.removeKey("/Metadata");
            result.addPage(page, false);
        }
        QPDFWriter writer(sanitized);
        writer.setOutputMemory();
        writer.setObjectStreamMode(qpdf_o_disable);
        writer.write();
        auto bytes = writer.getBufferSharedPointer();
        if (!bytes || !bytes->getSize() || bytes->getSize() > max_bytes ||
            original.anyWarnings() || sanitized.anyWarnings()) {
            return 69;
        }
        return std::fwrite(bytes->getBuffer(), 1, bytes->getSize(), stdout) == bytes->getSize() &&
            std::fflush(stdout) == 0 ? 0 : 70;
    } catch (...) {
        // The parent reports a fixed error code, not document data in exceptions.
        return 71;
    }
}

