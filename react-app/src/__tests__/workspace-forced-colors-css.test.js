import { readFileSync } from 'node:fs';

test('Workspace forced-color boundaries preserve user palette, native disabled styling, and keyboard focus', () => {
  const style = document.createElement('style');
  style.textContent = readFileSync('src/styles/workspace-contrast.css', 'utf8');
  document.head.append(style);
  try {
    const [forced] = style.sheet.cssRules;
    expect(style.sheet.cssRules).toHaveLength(1);
    expect(forced.conditionText).toBe('(forced-colors: active)');
    const [control, field, focus] = forced.cssRules;
    expect(forced.cssRules).toHaveLength(3);
    expect(control.style.getPropertyValue('outline').toLowerCase()).toBe('1px solid canvastext');
    expect(field.style.getPropertyValue('border-color').toLowerCase()).toBe('fieldtext');
    expect(field.style.getPropertyValue('background-color').toLowerCase()).toBe('field');
    expect(focus.style.getPropertyValue('outline').toLowerCase()).toBe('3px solid canvastext');
    expect(focus.style.getPropertyValue('outline-offset')).toBe('2px');
    for (const rule of [control, field, focus]) {
      expect(rule.selectorText).toMatch(/^\.base2-workspace /);
      expect(rule.selectorText).toContain(':not(:disabled)');
      expect(rule.style.getPropertyValue('forced-color-adjust')).toBe('');
    }
    const shell = document.createElement('div');
    shell.innerHTML = '<button class="base2-button"></button><div class="base2-workspace"><button role="tab">Tab</button><button role="tab" disabled>Disabled</button><input type="search"><input type="checkbox"><select disabled></select></div>';
    expect([...shell.querySelectorAll(control.selectorText)].map(node => node.textContent)).toEqual(['Tab']);
    expect([...shell.querySelectorAll(field.selectorText)].map(node => node.type)).toEqual(['search']);
  } finally {
    style.remove();
  }
});
