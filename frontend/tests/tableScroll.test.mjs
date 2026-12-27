import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { scrollTablePageFirst, pageKeyDelta } = await load("lib/tableScroll.ts");

// A small layout model clamps scroll positions and moves the box with its scrollport.
function layout({ top = 600, height = 656, page = 0, max = 1000, nested = false,
  portHeight = 700, rows = 3000 } = {}) {
  const owner = {
    scrollTop: page, clientHeight: portHeight, scrollHeight: portHeight + max, clientTop: 2,
    parentElement: null, getBoundingClientRect: () => ({ top: 98 }),
    scrollBy({ top: delta }) {
      this.scrollTop = Math.max(0, Math.min(max, this.scrollTop + delta));
    },
  };
  const win = {
    innerHeight: 768, scrollY: nested ? 0 : page,
    scrollBy({ top: delta }) { this.scrollY = Math.max(0, Math.min(max, this.scrollY + delta)); },
  };
  const box = {
    parentElement: nested ? owner : null, clientHeight: height, scrollHeight: rows, scrollTop: 0,
    getBoundingClientRect() {
      const y = top - (nested ? owner.scrollTop : win.scrollY);
      return { top: y, bottom: y + height };
    },
  };
  const originals = Object.fromEntries(["window", "document", "getComputedStyle"]
    .map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  globalThis.window = win;
  globalThis.document = {
    scrollingElement: {}, querySelector: () => ({ getBoundingClientRect: () => ({ bottom: 56 }) }),
  };
  globalThis.getComputedStyle = () => ({ overflowY: "auto" });
  return { box, owner, win, restore() {
    for (const [key, descriptor] of Object.entries(originals)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  } };
}

function scenario(options, check) {
  const state = layout(options);
  try { check(state); } finally { state.restore(); }
}

test("page movement and table remainder preserve a wheel step", () => {
  scenario({}, ({ box, win }) => {
    assert.equal(scrollTablePageFirst(box, 300), true);
    assert.equal(win.scrollY, 300);
    assert.equal(box.scrollTop, 0);
    assert.equal(scrollTablePageFirst(box, 300), true);
    assert.equal(win.scrollY, 488);
    assert.equal(box.scrollTop, 112);
    assert.equal(scrollTablePageFirst(box, 300), false); // native rows once fully visible
  });
});

for (const delta of [100, -100]) {
  test(`a covered header is revealed before scrolling rows (${delta})`, () => {
    scenario({ page: 630 }, ({ box, win }) => {
      box.scrollTop = 400;
      assert.equal(scrollTablePageFirst(box, delta), true);
      assert.equal(box.getBoundingClientRect().top, 56);
      assert.equal(win.scrollY, 544);
      assert.equal(box.scrollTop, 400 + delta);
    });
  });
}

test("only the nearest scrolling container moves, including its border inset", () => {
  scenario({ nested: true, top: 600, height: 200, portHeight: 400 }, ({ box, owner, win }) => {
    assert.equal(scrollTablePageFirst(box, 400), true);
    assert.equal(owner.scrollTop, 300);
    assert.equal(box.scrollTop, 100);
    assert.equal(win.scrollY, 0);
  });
});

test("a table taller than its scrollport aligns at its top without oscillation", () => {
  scenario({ nested: true, top: 200, portHeight: 300 }, ({ box, owner }) => {
    assert.equal(scrollTablePageFirst(box, 200), true);
    assert.equal(owner.scrollTop, 100);
    assert.equal(box.scrollTop, 100);
    assert.equal(scrollTablePageFirst(box, 200), false);
  });
});

test("clamped page movement leaves the full remainder for rows", () => {
  scenario({ max: 100 }, ({ box, win }) => {
    assert.equal(scrollTablePageFirst(box, 300), true);
    assert.equal(win.scrollY, 100);
    assert.equal(box.scrollTop, 200);
  });
});

test("an immovable page or a short table keeps native scrolling", () => {
  scenario({ max: 0 }, ({ box }) => assert.equal(scrollTablePageFirst(box, 100), false));
  scenario({ rows: 656 }, ({ box }) => assert.equal(scrollTablePageFirst(box, 100), false));
  scenario({}, ({ box }) => assert.equal(scrollTablePageFirst(box, -100), false));
});

test("page keys use the visible reading area and respect reverse space", () => {
  scenario({ top: 618 }, ({ box }) => {
    assert.equal(pageKeyDelta(box, "PageDown", false), 131);
    assert.equal(pageKeyDelta(box, " ", false), 131);
    assert.equal(pageKeyDelta(box, "PageUp", false), -131);
    assert.equal(pageKeyDelta(box, " ", true), -131);
    assert.equal(pageKeyDelta(box, "ArrowDown", false), null);
    assert.equal(scrollTablePageFirst(box, 131), true);
    assert.equal(box.scrollTop, 0);
  });
});

for (const delta of [100, 8, 623]) {
  test(`downward input at the last row keeps native chaining (${delta})`, () => {
    scenario({ page: 630 }, ({ box, win }) => {
      box.scrollTop = box.scrollHeight - box.clientHeight;
      const before = box.scrollTop;
      assert.equal(scrollTablePageFirst(box, delta), false);
      assert.equal(win.scrollY, 630);
      assert.equal(box.scrollTop, before);
    });
  });
}

test("page keys reveal the page by its viewport without advancing rows", () => {
  scenario({ top: 618 }, ({ box, win }) => {
    const delta = pageKeyDelta(box, "PageDown", false);
    assert.equal(scrollTablePageFirst(box, delta, true), true);
    assert.equal(win.scrollY, 506); // capped by the hidden part of the box
    assert.equal(box.scrollTop, 0);
  });
  scenario({ top: 900, height: 1000 }, ({ box, win }) => {
    assert.equal(scrollTablePageFirst(box, 131, true), true);
    assert.equal(win.scrollY, Math.floor(win.innerHeight * 0.875));
    assert.equal(box.scrollTop, 0);
  });
  scenario({ max: 100 }, ({ box, win }) => {
    assert.equal(scrollTablePageFirst(box, 131, true), true);
    assert.equal(win.scrollY, 100); // a clamped page still leaves the rows alone
    assert.equal(box.scrollTop, 0);
  });
  scenario({ nested: true, height: 200, top: 900, portHeight: 400 },
    ({ box, owner, win }) => {
      assert.equal(scrollTablePageFirst(box, 131, true), true);
      assert.equal(owner.scrollTop, Math.floor(owner.clientHeight * 0.875));
      assert.equal(win.scrollY, 0);
      assert.equal(box.scrollTop, 0);
    });
});
