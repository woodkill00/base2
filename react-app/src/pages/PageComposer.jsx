import React, { useEffect, useRef, useState } from 'react';
import { pageComposerAPI } from '../services/pageComposer';

const labels = { hero: 'Hero', services: 'Services', faq: 'FAQ', contact: 'Contact' };
const defaults = (kind) => {
  const section = { id: crypto.randomUUID(), kind, title: labels[kind] };
  if (kind === 'faq') return { ...section, items: [{ question: '', answer: '' }] };
  if (kind === 'services') return { ...section, items: [{ title: '', text: '' }] };
  return { ...section, text: '' };
};

function SectionPreview({ blocks }) {
  return (
    <section aria-label="Draft only preview">
      {blocks.map((block) => (
        <section key={block.id}>
          <h3>{block.title}</h3>
          {block.text && <p>{block.text}</p>}
          {block.imageAlt && <p>Selected image: {block.imageAlt}</p>}
          {block.items?.map((item, index) => (
            <section key={index}>
              <h4>{item.title ?? item.question}</h4>
              <p>{item.text ?? item.answer}</p>
            </section>
          ))}
        </section>
      ))}
    </section>
  );
}

export default function PageComposer(props) {
  return <ComposerSession key={props.pageId} {...props} />;
}

function ComposerSession({ pageId, api = pageComposerAPI, canEdit = false, mediaOptions = [] }) {
  const [revision, setRevision] = useState(null);
  const [blocks, setBlocks] = useState([]);
  const [kind, setKind] = useState('hero');
  const [refresh, setRefresh] = useState(0);
  const [status, setStatus] = useState('Loading private draft.');
  const [busy, setBusy] = useState(false);
  const saving = useRef(null);
  useEffect(() => () => saving.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    setRevision(null);
    setBlocks([]);
    setBusy(false);
    setStatus('Loading private draft.');
    api
      .read(pageId, { signal: controller.signal })
      .then((draft) => {
        if (!controller.signal.aborted) {
          setBlocks(draft.layout.blocks);
          setRevision(draft.revision);
          setStatus('Private draft loaded.');
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus('Could not load this private draft.');
      });
    return () => controller.abort();
  }, [api, pageId, refresh]);

  const update = (id, callback) =>
    setBlocks((previous) => previous.map((block) => (block.id === id ? callback(block) : block)));
  const move = (index, delta) => {
    setBlocks((previous) => {
      const result = [...previous];
      [result[index], result[index + delta]] = [result[index + delta], result[index]];
      return result;
    });
    setStatus(`Section moved to position ${index + delta + 1}.`);
  };
  const single = kind === 'hero' || kind === 'contact';
  async function save(event) {
    event.preventDefault();
    if (revision === null || !canEdit || saving.current) return;
    const controller = new AbortController();
    saving.current = controller;
    setBusy(true);
    setStatus('Saving private draft.');
    try {
      const draft = await api.save(
        pageId,
        { expectedRevision: revision, layout: { schemaVersion: 1, blocks } },
        { signal: controller.signal }
      );
      if (controller.signal.aborted) return;
      setRevision(draft.revision);
      setBlocks(draft.layout.blocks);
      setStatus('Draft saved for review. Nothing was published.');
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error?.response?.status === 409) {
        setStatus('A newer draft exists. Review your unsaved edits before reloading.');
      } else {
        setStatus('Could not save this draft. Your current edits were kept.');
      }
    } finally {
      saving.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <section aria-label="Page and section composer">
      <h2>Page and section composer</h2>
      <p role="status">{status}</p>
      {status.includes('newer draft') && (
        <button type="button" onClick={() => setRefresh((value) => value + 1)}>
          Discard local edits and reload
        </button>
      )}
      {revision !== null && (
        <>
          <form onSubmit={save}>
            <fieldset disabled={!canEdit || busy}>
              <legend>Private draft sections</legend>
              <label>
                Section to add{' '}
                <select value={kind} onChange={(event) => setKind(event.target.value)}>
                  {Object.entries(labels).map(([key, label]) => (
                    <option value={key} key={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                disabled={
                  blocks.length >= 16 || (single && blocks.some((block) => block.kind === kind))
                }
                onClick={() => setBlocks((previous) => [...previous, defaults(kind)])}
              >
                Add section
              </button>
              <ol>
                {blocks.map((block, index) => (
                  <li key={block.id}>
                    <fieldset>
                      <legend>
                        {index + 1}. {labels[block.kind]}
                      </legend>
                      <label>
                        Title{' '}
                        <input
                          required
                          maxLength={120}
                          value={block.title}
                          onChange={(event) =>
                            update(block.id, (current) => ({
                              ...current,
                              title: event.target.value,
                            }))
                          }
                        />
                      </label>
                      {'text' in block && (
                        <label>
                          Text{' '}
                          <textarea
                            maxLength={1000}
                            value={block.text}
                            onChange={(event) =>
                              update(block.id, (current) => ({
                                ...current,
                                text: event.target.value,
                              }))
                            }
                          />
                        </label>
                      )}
                      {block.kind === 'hero' && (
                        <>
                          <label>
                            Approved image{' '}
                            <select
                              value={block.assetId ?? ''}
                              onChange={(event) => {
                                const assetId = event.target.value || null;
                                update(block.id, (current) => ({
                                  ...current,
                                  assetId,
                                  imageAlt: assetId ? (current.imageAlt ?? '') : null,
                                }));
                              }}
                            >
                              <option value="">No image</option>
                              {block.assetId &&
                                !mediaOptions.some((item) => item.id === block.assetId) && (
                                  <option value={block.assetId}>Previously selected image</option>
                                )}
                              {mediaOptions.map((item) => (
                                <option key={item.id} value={item.id}>
                                  {item.label}
                                </option>
                              ))}
                            </select>
                          </label>
                          {block.assetId && (
                            <label>
                              Image description{' '}
                              <input
                                required
                                maxLength={120}
                                value={block.imageAlt ?? ''}
                                onChange={(event) =>
                                  update(block.id, (current) => ({
                                    ...current,
                                    imageAlt: event.target.value,
                                  }))
                                }
                              />
                            </label>
                          )}
                        </>
                      )}
                      {block.items?.map((item, itemIndex) => (
                        <fieldset key={itemIndex}>
                          <legend>Item {itemIndex + 1}</legend>
                          {Object.entries(item).map(([field, value]) => (
                            <label key={field}>
                              {field === 'text'
                                ? 'Description'
                                : field[0].toUpperCase() + field.slice(1)}{' '}
                              <input
                                required={field === 'title' || field === 'question'}
                                value={value}
                                maxLength={field === 'title' || field === 'question' ? 120 : 1000}
                                onChange={(event) => {
                                  const next = event.target.value;
                                  update(block.id, (current) => ({
                                    ...current,
                                    items: current.items.map((row, position) =>
                                      position === itemIndex ? { ...row, [field]: next } : row
                                    ),
                                  }));
                                }}
                              />
                            </label>
                          ))}
                          <button
                            type="button"
                            disabled={block.items.length <= 1}
                            onClick={() =>
                              update(block.id, (current) => ({
                                ...current,
                                items: current.items.filter((_, i) => i !== itemIndex),
                              }))
                            }
                          >
                            Remove item
                          </button>
                        </fieldset>
                      ))}
                      {block.items && (
                        <button
                          type="button"
                          disabled={block.items.length >= 8}
                          onClick={() =>
                            update(block.id, (current) => ({
                              ...current,
                              items: [...current.items, defaults(current.kind).items[0]],
                            }))
                          }
                        >
                          Add item
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={index === 0}
                        aria-label={`Move ${labels[block.kind]} up`}
                        onClick={() => move(index, -1)}
                      >
                        Move up
                      </button>
                      <button
                        type="button"
                        disabled={index === blocks.length - 1}
                        aria-label={`Move ${labels[block.kind]} down`}
                        onClick={() => move(index, 1)}
                      >
                        Move down
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove ${labels[block.kind]}`}
                        onClick={() =>
                          setBlocks((prior) => prior.filter(({ id }) => id !== block.id))
                        }
                      >
                        Remove section
                      </button>
                    </fieldset>
                  </li>
                ))}
              </ol>
              <button type="submit">Save draft</button>
            </fieldset>
          </form>
          <SectionPreview blocks={blocks} />
        </>
      )}
    </section>
  );
}
