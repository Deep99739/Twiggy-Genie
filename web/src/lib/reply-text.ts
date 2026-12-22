// Genie writes with light markdown: **bold**, bullets and numbers. This turns a reply into
// plain pieces to show. Never HTML and never a link: a reply can quote restaurant text.

export interface Run {
  text: string;
  bold: boolean;
}

export type Block =
  | { kind: "text"; runs: Run[] }
  | { kind: "list"; start: number | null; items: Run[][] };

/** "Try **Dal Makhani**" as plain and bold runs. A mark still open (the reply is arriving)
 * makes the rest bold, so stars never show. */
export function runs(text: string): Run[] {
  return text
    .split("**")
    .map((part, i) => ({ text: part, bold: i % 2 === 1 }))
    .filter((run) => run.text !== "");
}

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBER = /^\s*(\d{1,3})[.)]\s+(.*)$/;

export function replyBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let lines: string[] = [];
  const endText = () => {
    const body = lines.join("\n").trim();
    if (body) blocks.push({ kind: "text", runs: runs(body) });
    lines = [];
  };
  for (const raw of text.split("\n")) {
    const line = raw.replace(/^#{1,6}\s+/, "");
    const bullet = BULLET.exec(line);
    const number = NUMBER.exec(line);
    if (!bullet && !number) {
      if (line.trim() === "") endText();
      else lines.push(line);
      continue;
    }
    endText();
    const item = runs((bullet?.[1] ?? number?.[2] ?? "").trim());
    const last = blocks.at(-1);
    if (last?.kind === "list" && (last.start === null) === (number === null)) last.items.push(item);
    else blocks.push({ kind: "list", start: number ? Number(number[1]) : null, items: [item] });
  }
  endText();
  return blocks;
}
