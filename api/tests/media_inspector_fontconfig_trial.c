#include <fontconfig/fontconfig.h>
#include <stdio.h>
#include <string.h>

int main(void)
{
    static const FcChar8 rules[] =
        "<fontconfig><match target=\"pattern\">"
        "<test name=\"family\" compare=\"eq\"><string>Base2 Source</string></test>"
        "<edit name=\"family\" mode=\"assign\"><string>Base2 Substitute</string></edit>"
        "</match></fontconfig>";
    FcConfig *config = FcConfigCreate();
    FcPattern *pattern = FcPatternCreate();
    FcChar8 *family = NULL;
    int passed = config && pattern &&
        FcConfigParseAndLoadFromMemory(config, rules, FcTrue) &&
        FcPatternAddString(pattern, FC_FAMILY, (const FcChar8 *)"Base2 Source") &&
        FcConfigSubstitute(config, pattern, FcMatchPattern) &&
        FcPatternGetString(pattern, FC_FAMILY, 0, &family) == FcResultMatch &&
        strcmp((const char *)family, "Base2 Substitute") == 0;
    if (pattern != NULL) FcPatternDestroy(pattern);
    if (config != NULL) FcConfigDestroy(config);
    puts(passed ? "Fontconfig libxml2 config and family substitution passed" :
                  "Fontconfig libxml2 config and family substitution failed");
    return passed ? 0 : 1;
}
