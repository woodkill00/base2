import { readFileSync } from 'node:fs';

test('Operations high contrast uses solid system surfaces and visible control and focus boundaries', () => {
  const style = document.createElement('style');
  style.textContent = readFileSync('src/styles/operations-forced-colors.css', 'utf8');
  document.head.append(style);
  try {
    const [forced] = style.sheet.cssRules;
    expect(style.sheet.cssRules).toHaveLength(1);
    expect(forced.conditionText).toBe('(forced-colors: active)');
    const rules = [...forced.cssRules];
    const [shell, frame, pseudo, card, backdrop, control, focus] = rules;
    expect(rules).toHaveLength(7);
    expect(shell.selectorText).toContain(':has(.operations-center)');
    expect(shell.style.background.toLowerCase()).toBe('canvas');
    expect(frame.style.getPropertyValue('background-image')).toBe('none');
    expect(frame.style.getPropertyValue('backdrop-filter')).toBe('none');
    expect(pseudo.style.content).toBe('none');
    expect(card.style.background.toLowerCase()).toBe('canvas');
    expect(card.style.getPropertyValue('border-color').toLowerCase()).toBe('canvastext');
    expect(backdrop.style.background).toBe('transparent');
    expect(control.style.getPropertyValue('border-color').toLowerCase()).toBe('buttontext');
    expect(control.selectorText).toContain(':not(:disabled)');
    expect(focus.style.outline.toLowerCase()).toBe('3px solid highlight');
    expect(focus.selectorText).not.toContain('.operations-cancel-modal');
    const nativeCase = readFileSync('e2e/operations/operations-release.spec.ts', 'utf8');
    expect(nativeCase).toContain("expect(keepJob).toHaveCSS('outline-width', '2px')");
    expect(nativeCase).toContain("expect(keepJob).toHaveCSS('outline-offset', '3px')");
    for (const rule of rules) {
      expect(rule.selectorText).toMatch(/operations-(center|cancel-modal)/);
      expect(rule.style.getPropertyValue('forced-color-adjust')).toBe('');
    }
    expect(readFileSync('src/pages/OperationsCenter.jsx','utf8')).toContain("import '../styles/operations-forced-colors.css'");
  } finally { style.remove(); }
});
