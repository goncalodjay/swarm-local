/** Plain text safe for one terminal row. */
export function terminalText(text: string): string {
  return text.replace(/\t/g, "    ").replace(/[\x00-\x1f\x7f-\x9f]/g, "");
}

/** Complete Markdown as terminal-safe rows. */
export function markdownLines(text: string): string[] {
  return text.replace(/\r\n?/g, "\n").split("\n").map(terminalText);
}

/** One Markdown row wrapped to the available cell width. */
export function wrapMarkdownLine(line: string, width: number): string[] {
  if (line.length <= width) return [line];
  const rows: string[] = [];
  let rest = line;
  while (rest.length > width) {
    const space = rest.slice(0, width + 1).lastIndexOf(" ");
    const cut = space > 0 ? space : width;
    rows.push(rest.slice(0, cut));
    rest = rest.slice(cut).replace(/^ /, "");
  }
  rows.push(rest);
  return rows;
}
