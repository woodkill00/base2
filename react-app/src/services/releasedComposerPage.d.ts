export type ReleaseBinding = Readonly<{
  siteId: string;
  generation: number;
  releaseId: string;
  manifestDigest: string;
}>;

export type ApprovedReleaseImage = Readonly<{
  assetId: string;
  sha256: string;
  mediaType: 'image/avif' | 'image/jpeg' | 'image/png' | 'image/webp';
}>;

type DraftTextBlock = { id: string; title: string };
type ActiveLayoutBlock =
  | (DraftTextBlock & {
      kind: 'hero';
      text: string;
      assetId?: string | null;
      imageAlt?: string | null;
    })
  | (DraftTextBlock & { kind: 'services'; items: Array<{ title: string; text: string }> })
  | (DraftTextBlock & { kind: 'faq'; items: Array<{ question: string; answer: string }> })
  | (DraftTextBlock & { kind: 'contact'; text: string });

export type ActiveComposerProjectionV1 = ReleaseBinding & {
  kind: 'active-composer-page';
  path: string;
  title: string;
  page: {
    pageId: string;
    revision: number;
    layout: { schemaVersion: 1; blocks: ActiveLayoutBlock[] };
  };
  media: Record<string, Omit<ApprovedReleaseImage, 'assetId'>>;
  contactPath?: '/contact' | null;
};

export type ResolveReleasedMedia = (
  context: ReleaseBinding & ApprovedReleaseImage
) => (ReleaseBinding & ApprovedReleaseImage & { url: string }) | null;

declare const validatedPublicView: unique symbol;
export type ReleasedComposerPageView = ReleaseBinding & {
  readonly [validatedPublicView]: true;
  readonly path: string;
  readonly title: string;
  readonly pageId: string;
  readonly revision: number;
  readonly blocks: ReadonlyArray<
    | (DraftTextBlock & {
        readonly kind: 'hero';
        readonly text: string;
        readonly image: Readonly<{ src: string; alt: string }> | null;
      })
    | (DraftTextBlock & {
        readonly kind: 'services' | 'faq';
        readonly items: ReadonlyArray<Readonly<{ heading: string; text: string }>>;
      })
    | (DraftTextBlock & {
        readonly kind: 'contact';
        readonly text: string;
        readonly contactPath: '/contact' | null;
      })
  >;
};

export function createReleasedComposerPage(
  trustedProjection: unknown,
  context: { siteId: string; path: string; resolveReleasedMedia?: ResolveReleasedMedia }
): ReleasedComposerPageView | null;
export function isReleasedComposerPage(view: unknown): view is ReleasedComposerPageView;
