import { readFileSync } from 'node:fs';

test('Workspace forced-color boundaries preserve user palette, native disabled styling, and keyboard focus', () => {
  const style = document.createElement('style');
  style.textContent = readFileSync('src/styles/workspace-contrast.css', 'utf8');
  document.head.append(style);
  try {
    const [forced] = style.sheet.cssRules;
    expect(style.sheet.cssRules).toHaveLength(1);
    expect(forced.conditionText).toBe('(forced-colors: active)');
    const [control, field, schemaCard, group, choiceFocus, focus] = forced.cssRules;
    expect(forced.cssRules).toHaveLength(6);
    expect(control.style.getPropertyValue('outline').toLowerCase()).toBe('1px solid canvastext');
    expect(field.style.getPropertyValue('border-color').toLowerCase()).toBe('fieldtext');
    expect(field.style.getPropertyValue('background-color').toLowerCase()).toBe('field');
    expect(focus.style.getPropertyValue('outline').toLowerCase()).toBe('3px solid canvastext');
    expect(focus.style.getPropertyValue('outline-offset')).toBe('2px');
    expect(group.style.getPropertyValue('border-color').toLowerCase()).toBe('canvastext');
    expect(choiceFocus.style.getPropertyValue('outline').toLowerCase()).toBe('3px solid canvastext');
    expect(choiceFocus.selectorText).toContain("input[type='checkbox']:enabled:focus-visible");
    expect(schemaCard.selectorText).toBe('.base2-workspace .workspace-schema-field');
    expect(schemaCard.style.getPropertyValue('background-color').toLowerCase()).toBe('canvas');
    expect(schemaCard.style.getPropertyValue('color').toLowerCase()).toBe('canvastext');
    expect(schemaCard.style.getPropertyValue('border-color').toLowerCase()).toBe('canvastext');
    expect(schemaCard.style.getPropertyValue('forced-color-adjust')).toBe('');
    expect(group.selectorText).not.toContain('.workspace-schema-field');
    expect(group.selectorText).toContain(".workspace-export-field:has(input[type='checkbox']:enabled)");
    expect(choiceFocus.style.getPropertyValue('forced-color-adjust')).toBe('');
    expect(group.style.getPropertyValue('forced-color-adjust')).toBe('');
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
