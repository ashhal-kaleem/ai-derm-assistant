// Word blur: the heading generates word by word, the ReactBits Text Generate
// Effect. Each word starts blurred and transparent and settles in on a stagger;
// the animation itself lives in css/motion.css so it runs before JavaScript has
// to do anything.
//
// The markup keeps the spaces between words as real text nodes, not margins, so
// the heading still reads as a sentence to a screen reader and to copy-paste.
//
//   wordBlurMarkup(["A second look", "at your skin."])
//
// returns the h1's inner HTML: each line a block-level span, each word an
// inline-block span carrying its index in --i.

export function wordBlurMarkup(lines) {
  let index = 0;
  return lines
    .map((line) =>
      `<span class="gen-line">${line
        .split(" ")
        .map((word) => `<span class="gen-word" style="--i:${index++}">${word}</span>`)
        .join(" ")}</span>`
    )
    .join(" ");
}
