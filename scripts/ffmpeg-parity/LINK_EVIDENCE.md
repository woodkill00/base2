# Static media link evidence

The existing builder version report is not proof of what ships. Keep it as the
source/build inventory. For each exact final executable, compare it with a GNU
ld memory-map receipt. Use the regular compiler during configure and capture
separate private maps only for each final link.

1. Configure FFmpeg with the fixed compiler wrapper as its linker. Run the
   original build and media checks. Reject unexpected or duplicate final map
   targets; the wrapper recognizes both ffmpeg/ffprobe and their _g forms.
2. Run link_receipt.py before leaving the builder, using the actual link
   working directory and the exact shipped executable (after the planned
   strip). Export only its JSON, not the private raw map. Keep each binary's
   receipt separate even if some dependency sets overlap.
3. Match the binary hashes to the files copied into the production image,
   and match archive hashes/owners against the source recipe or signed APK
   records. Emit positively linked native components alongside, never in
   place of, the raw image inventory. Unknown source identity is a coverage
   gap, not a passed scan and not a reason to suppress an existing finding.
4. First reconciliation cases: FDK AAC is built but optional; verify the
   effective configure flag and both final maps. Highway is vendored by
   JPEG XL 0.11.2 at revision 457c891775a7397bdb0376bb1031e6e027af1c48
   (v1.2.0); match archive provenance and check actual contributions.
   For libpng and Brotli static inputs, use the installed APK owner if an
   archive actually contributes an allocated section. The receipt distinguishes
   retained objects from unused linker arguments and build-only packages.

The prototype does not modify release requirements, severity handling, SBOM
policy, existing builds, or the first integrated test. Run its offline check
with python3 -m unittest discover -s scripts/ffmpeg-parity -p test_link_receipt.py.

The opt-in `link_variant.py` generator takes the exact hash-pinned no-Expat
Dockerfile. It preserves FFmpeg's GCC/G++ driver selection and all 52
configuration switches, and creates a separate local export target for bounded
JSON results. It is deliberately not called by the first integrated workflow.
An incomplete origin report can leave the builder for diagnosis; it cannot
qualify as complete security inventory.

`bash scripts/ffmpeg-parity/freetype_inputs.sh NEW_DIRECTORY` stages only
hash-verified source inputs: the original FreeType release, all three distro
patches at the exact Alpine package origin, and the upstream advisory fix.
Alpine's subpixel patch intentionally uses ordinary patch offset/fuzz handling
against the verified package source. The upstream fix must apply and reverse
cleanly after the distro patches. This is input preparation, not proof of the
final archive, build options, or link ancestry.

The independent `font_order_variant.py` first creates the opt-in linker
variant, then moves the verified Fontconfig install and identity checks ahead
of Cairo and Pango. Its Pango configuration cannot fetch a fallback, and the
build checks for the Cairo and Pango font backends instead of inferring them
from FFmpeg's final configuration. Its builder metadata supplies pinned
Cairo, Pango and GLib versions for reconciliation only when their archives
contributed to the exact executable. It is not part of the active first run
and does not yet include the FreeType rebuild.

`svg_text_fixture.py FFMPEG /path/to/DejaVuSans.ttf` is a targeted smoke with
a known font and a blank control. It tests ordinary text, unlike a solid SVG
rectangle or a separate subtitle render. The fixture font is isolated and is
not a claim that the release image includes a system font.
