/**
 * Browser adapter for a public, server-verified active-release projection.
 * This checks the caller's requested route/site and exact release bindings. It does
 * not make untrusted input public, verify a signature, or authorize publication.
 * Do not call it on draft endpoints, local previews, or an editor save response.
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DIGEST = /^[0-9a-f]{64}$/;
const SITE = /^[a-z][a-z0-9-]{2,62}$/;
const SEGMENT = /^[a-zA-Z0-9][a-zA-Z0-9_.~-]{0,62}$/;
const RESERVED = new Set(['api', 'admin', 'account', 'health', 'internal', 'ops', 'preview']);
const IMAGE_TYPES = new Set(['image/avif', 'image/jpeg', 'image/png', 'image/webp']);
const approvedViews = new WeakSet();
const MAX_JSON_BYTES = 32768;

const object = (value) => !!value && typeof value === 'object' && !Array.isArray(value);
const closed = (value, fields, required = fields) =>
  object(value) &&
  Object.keys(value).every((key) => fields.includes(key)) &&
  required.every((key) => Object.hasOwn(value, key));
const match = (value, pattern) => typeof value === 'string' && pattern.test(value);
const integer = (value) => Number.isSafeInteger(value) && value > 0;
const text = (value, max, min = 0) =>
  typeof value === 'string' &&
  value.length <= max &&
  value.trim().length >= min &&
  !value.includes('\u0000');

function sitePath(value) {
  if (value === '/') return true;
  if (typeof value !== 'string' || value.length > 200 || !value.startsWith('/')) return false;
  const route = value.slice(1).split('/');
  return (
    route.every((part) => SEGMENT.test(part)) &&
    !RESERVED.has(route[0].toLowerCase()) &&
    !['/robots.txt', '/sitemap.xml'].includes(value.toLowerCase())
  );
}

function imageURL(resolve, version, assetId, reference) {
  if (typeof resolve !== 'function' || !reference) return null;
  let value;
  try {
    value = resolve(Object.freeze({ ...version, assetId, ...reference }));
  } catch {
    return null;
  }
  if (
    !closed(value, [
      'siteId',
      'generation',
      'releaseId',
      'manifestDigest',
      'assetId',
      'sha256',
      'mediaType',
      'url',
    ])
  )
    return null;
  if (
    Object.entries({ ...version, assetId, ...reference }).some(
      ([key, bound]) => value[key] !== bound
    )
  ) {
    return null;
  }

  // No configured route exists yet. A future explicitly opted-in resolver must
  // return one exact same-origin path with the version and digest in the path.
  // Never accept an arbitrary URL, redirects, signing query values, or an alias.
  const suffix =
    '/' +
    [
      version.siteId,
      version.generation,
      version.releaseId,
      version.manifestDigest,
      assetId,
      reference.sha256,
    ].join('/');
  const url = value.url;
  if (
    typeof url !== 'string' ||
    url.length > 480 ||
    !url.startsWith('/') ||
    !url.endsWith(suffix)
  ) {
    return null;
  }
  const prefix = url.slice(1, -suffix.length).split('/');
  if (prefix[0] !== 'api' || prefix.length < 2 || !prefix.every((part) => SEGMENT.test(part)))
    return null;
  return url;
}

function blockView(block, context) {
  const { version, media, resolveReleasedMedia, contactPath } = context;
  if (!object(block) || !match(block.id, UUID) || !text(block.title, 120, 1)) return null;
  const { id, kind, title } = block;
  switch (kind) {
    case 'hero': {
      if (
        !closed(
          block,
          ['id', 'kind', 'title', 'text', 'assetId', 'imageAlt'],
          ['id', 'kind', 'title', 'text']
        ) ||
        !text(block.text, 1000)
      )
        return null;
      const hasImage =
        (block.assetId !== null && block.assetId !== undefined) ||
        (block.imageAlt !== null && block.imageAlt !== undefined);
      if (
        hasImage &&
        (!match(block.assetId, UUID) ||
          !text(block.imageAlt, 120, 1) ||
          !Object.hasOwn(media, block.assetId))
      )
        return null;
      const src = hasImage
        ? imageURL(resolveReleasedMedia, version, block.assetId, media[block.assetId])
        : null;
      return {
        id,
        kind,
        title,
        text: block.text,
        image: src ? { src, alt: block.imageAlt } : null,
      };
    }
    case 'services':
    case 'faq': {
      if (
        !closed(block, ['id', 'kind', 'title', 'items']) ||
        !Array.isArray(block.items) ||
        block.items.length < 1 ||
        block.items.length > 8
      )
        return null;
      const fields = kind === 'services' ? ['title', 'text'] : ['question', 'answer'];
      const items = block.items.map((item) =>
        closed(item, fields) && text(item[fields[0]], 120, 1) && text(item[fields[1]], 1000)
          ? { heading: item[fields[0]], text: item[fields[1]] }
          : null
      );
      return items.every(Boolean) ? { id, kind, title, items } : null;
    }
    case 'contact':
      return closed(block, ['id', 'kind', 'title', 'text']) && text(block.text, 1000)
        ? { id, kind, title, text: block.text, contactPath }
        : null;
    default:
      return null;
  }
}

function freezeView(value) {
  if (object(value) || Array.isArray(value)) {
    Object.values(value).forEach(freezeView);
    Object.freeze(value);
  }
  return value;
}

export function isReleasedComposerPage(view) {
  return object(view) && approvedViews.has(view);
}

/**
 * DTO v1 is versioned with the release generation and the exact composer revision.
 * All nested keys are closed; a draft shape, lead data, layout HTML, or a mismatch
 * results in null so the existing page is not replaced by an unproved layout.
 */
export function createReleasedComposerPage(
  projection,
  { siteId, path, resolveReleasedMedia } = {}
) {
  const columns = [
    'kind',
    'siteId',
    'generation',
    'releaseId',
    'manifestDigest',
    'path',
    'title',
    'page',
    'media',
    'contactPath',
  ];
  if (
    !closed(projection, columns, columns.slice(0, -1)) ||
    projection.kind !== 'active-composer-page'
  )
    return null;
  const { generation, releaseId, manifestDigest, title, page, media, contactPath } = projection;
  if (
    !match(siteId, SITE) ||
    projection.siteId !== siteId ||
    !sitePath(path) ||
    projection.path !== path ||
    !integer(generation) ||
    !match(releaseId, UUID) ||
    !match(manifestDigest, DIGEST) ||
    !text(title, 240, 1) ||
    !closed(page, ['pageId', 'revision', 'layout']) ||
    !match(page.pageId, UUID) ||
    !integer(page.revision) ||
    page.revision > 2147483646 ||
    !closed(page.layout, ['schemaVersion', 'blocks']) ||
    page.layout.schemaVersion !== 1 ||
    !Array.isArray(page.layout.blocks) ||
    page.layout.blocks.length > 16 ||
    !object(media) ||
    (contactPath !== null && contactPath !== undefined && contactPath !== '/contact')
  )
    return null;

  const mediaEntries = Object.entries(media);
  if (
    mediaEntries.length > 16 ||
    !mediaEntries.every(
      ([id, reference]) =>
        match(id, UUID) &&
        closed(reference, ['sha256', 'mediaType']) &&
        match(reference.sha256, DIGEST) &&
        IMAGE_TYPES.has(reference.mediaType)
    )
  )
    return null;

  const version = { siteId, generation, releaseId, manifestDigest };
  // First validate everything without resolving media so an invalid layout cannot
  // call the delivery adapter, even if a formerly valid media block comes first.
  const context = { version, media, contactPath: contactPath ?? null };
  const checked = page.layout.blocks.map((block) => blockView(block, context));
  if (
    !checked.every(Boolean) ||
    new Set(checked.map(({ id }) => id)).size !== checked.length ||
    ['hero', 'contact'].some((kind) => checked.filter((block) => block.kind === kind).length > 1) ||
    new TextEncoder().encode(JSON.stringify(page.layout)).length > MAX_JSON_BYTES
  )
    return null;

  const blocks = page.layout.blocks.map((block) =>
    blockView(block, { ...context, resolveReleasedMedia })
  );
  const view = freezeView({
    ...version,
    path,
    title,
    pageId: page.pageId,
    revision: page.revision,
    blocks,
  });
  approvedViews.add(view);
  return view;
}
