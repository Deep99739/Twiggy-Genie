import { describe, expect, it } from "vitest";
import { replyBlocks, runs } from "./reply-text";

const plain = (text: string) => ({ text, bold: false });
const bold = (text: string) => ({ text, bold: true });

describe("runs", () => {
  it("turns double stars into bold, and shows no stars", () => {
    expect(runs("How about **Chettinad Chicken** from Chaat Hub 1?")).toEqual([
      plain("How about "),
      bold("Chettinad Chicken"),
      plain(" from Chaat Hub 1?"),
    ]);
  });

  it("hides a mark that is still open while the reply arrives", () => {
    expect(runs("Try **Dal Mak")).toEqual([plain("Try "), bold("Dal Mak")]);
    expect(runs("Try **")).toEqual([plain("Try ")]);
  });

  it("leaves a single star and any markup as the text it is", () => {
    expect(runs("2 * 3 <b>x</b>")).toEqual([plain("2 * 3 <b>x</b>")]);
  });
});

describe("replyBlocks", () => {
  it("keeps a plain reply as one block, with its line breaks", () => {
    expect(replyBlocks("Here you go.\nAnything else?")).toEqual([{ kind: "text", runs: [plain("Here you go.\nAnything else?")] }]);
  });

  it("splits paragraphs, bullets and numbers", () => {
    expect(replyBlocks("Two ideas:\n\n* **Idli Sambar**, ₹100\n- Medu Vada\n\nWhich one?")).toEqual([
      { kind: "text", runs: [plain("Two ideas:")] },
      { kind: "list", start: null, items: [[bold("Idli Sambar"), plain(", ₹100")], [plain("Medu Vada")]] },
      { kind: "text", runs: [plain("Which one?")] },
    ]);
    expect(replyBlocks("2. Dosa\n3. Vada")).toEqual([{ kind: "list", start: 2, items: [[plain("Dosa")], [plain("Vada")]] }]);
  });

  it("does not take a price or a bold line for a list", () => {
    expect(replyBlocks("**Total** is ₹629.")).toEqual([{ kind: "text", runs: [bold("Total"), plain(" is ₹629.")] }]);
  });

  it("is empty for an empty reply", () => {
    expect(replyBlocks(" \n")).toEqual([]);
  });
});
