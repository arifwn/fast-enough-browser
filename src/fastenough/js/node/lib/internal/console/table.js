// The box drawing of console.table (`internal/console/table`).
'use strict';

const { getStringWidth } = require('internal/util/inspect');

const pad = (text, width) => ` ${text}${' '.repeat(width - getStringWidth(text) + 1)}`;

// `head` names the columns; `columns` holds each one's cells, holes empty.
function renderTable(head, columns) {
  const rows = columns.reduce((most, column) => Math.max(most, column.length), 0);
  const widths = head.map((name, i) => {
    let width = getStringWidth(name);
    for (let row = 0; row < rows; row++) {
      width = Math.max(width, getStringWidth(columns[i][row] ?? ''));
    }
    return width;
  });
  const rule = (left, middle, right) =>
    left + widths.map((width) => '─'.repeat(width + 2)).join(middle) + right;
  const line = (cells) =>
    `│${cells.map((cell, i) => pad(cell, widths[i])).join('│')}│`;
  const out = [rule('┌', '┬', '┐'), line(head), rule('├', '┼', '┤')];
  for (let row = 0; row < rows; row++) {
    out.push(line(head.map((_, i) => columns[i][row] ?? '')));
  }
  out.push(rule('└', '┴', '┘'));
  return out.join('\n');
}

module.exports = renderTable;
