import React, { useId, useState } from 'react';
import GlassCard from '../glass/GlassCard';
import { isReleasedComposerPage } from '../../services/releasedComposerPage';

function Copy({ value }) {
  return value ? <p className="whitespace-pre-wrap break-words">{value}</p> : null;
}

function FaqAnswer({ item }) {
  const contentId = useId();
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="rounded-lg border border-current/20 p-3">
      <h3>
        <button
          type="button"
          className="min-h-11 max-w-full break-words text-left font-semibold focus-visible:outline"
          aria-controls={contentId}
          aria-expanded={expanded}
          onClick={() => setExpanded((current) => !current)}
        >
          {item.heading}
        </button>
      </h3>
      <div id={contentId} hidden={!expanded} className="pt-2">
        <Copy value={item.text} />
      </div>
    </div>
  );
}

function PublicSection({ block }) {
  const labelId = useId();
  return (
    <section aria-labelledby={labelId} className="min-w-0 space-y-3">
      <h2 id={labelId} className="break-words text-2xl font-semibold tracking-tight">
        {block.title}
      </h2>
      {block.kind === 'hero' && (
        <>
          <Copy value={block.text} />
          {block.image && (
            <img
              className="h-auto max-w-full rounded-lg"
              src={block.image.src}
              alt={block.image.alt}
              loading="lazy"
              decoding="async"
            />
          )}
        </>
      )}
      {block.kind === 'services' && (
        <ul className="grid min-w-0 gap-3 sm:grid-cols-2">
          {block.items.map((item, index) => (
            <li key={index} className="min-w-0">
              <GlassCard className="space-y-2 p-4">
                <h3 className="break-words text-lg font-semibold">{item.heading}</h3>
                <Copy value={item.text} />
              </GlassCard>
            </li>
          ))}
        </ul>
      )}
      {block.kind === 'faq' && (
        <div className="space-y-2">
          {block.items.map((item, index) => (
            <FaqAnswer key={index} item={item} />
          ))}
        </div>
      )}
      {block.kind === 'contact' && (
        <>
          <Copy value={block.text} />
          {block.contactPath && (
            <a className="inline-block underline focus-visible:outline" href={block.contactPath}>
              Contact us
            </a>
          )}
        </>
      )}
    </section>
  );
}

/**
 * Accepts only an in-process adapter result. If missing or invalid, render no
 * composer content. Keep any fallback under the owning route's release policy.
 */
export default function ReleasedComposerPage({ view }) {
  if (!isReleasedComposerPage(view)) return null;
  return (
    <article
      key={`${view.siteId}:${view.generation}:${view.releaseId}:${view.pageId}:${view.revision}`}
      className="min-w-0 space-y-8"
    >
      <h1 className="break-words text-3xl font-semibold tracking-tight">{view.title}</h1>
      {view.blocks.map((block) => (
        <PublicSection key={block.id} block={block} />
      ))}
    </article>
  );
}
