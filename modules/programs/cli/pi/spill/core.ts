export const MIN_CHARS = 8000;
const HEAD_MAX = 15;
const HEAD_CHARS = 1200;
const TAIL_MAX = 40;
const TAIL_CHARS = 2800;
const LINE_CHARS = 240;

export const SPILLED_MODELS = new Set(["homelab/local"]);

export function spills(model: string | undefined, text: string): boolean {
  return model !== undefined && SPILLED_MODELS.has(model) && text.length > MIN_CHARS;
}

const mark = (line: string): string => (line.length > LINE_CHARS ? `${line.slice(0, LINE_CHARS)}…[cut]` : line);

function take(lines: string[], max: number, budget: number): string[] {
  const out: string[] = [];
  let used = 0;
  for (const raw of lines.slice(0, max)) {
    const line = mark(raw);
    if (used + line.length + 1 > budget && out.length > 0) break;
    out.push(line);
    used += line.length + 1;
  }
  return out;
}

export function excerpt(text: string, path: string): string {
  const lines = text.endsWith("\n") ? text.slice(0, -1).split("\n") : text.split("\n");
  const head = take(lines, HEAD_MAX, HEAD_CHARS);
  const rest = lines.slice(head.length);
  const tail = take(rest.slice(-TAIL_MAX).reverse(), TAIL_MAX, TAIL_CHARS).reverse();
  const omitted = lines.length - head.length - tail.length;
  return [
    `[shunt] the tool output was ${text.length} chars, ${lines.length} lines, saved in full to ${path}.`,
    "Showing the first and last lines. For the rest: grep or read a range of that file. Do not re-run the command just to see more.",
    ...head,
    ...(omitted > 0 ? [`[... ${omitted} lines omitted ...]`] : []),
    ...tail,
  ].join("\n");
}
