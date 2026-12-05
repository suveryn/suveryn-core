/**
 * A value of a fixed list the gateway describes (a state, an event's kind, a part; its description, suveryn-tracker#159)
 * in the reader's words. The words are typed against the generated list (`satisfies Record<…>` in the language files,
 * or a `switch` ending in `unlisted`), so a value without words fails the build. A value this version doesn't know (a
 * newer server than the page) gets the neutral words given, never its raw word, nothing, or another value's words.
 */

/** The words for ``value`` from a table of a list's words, or ``unknown`` for a value the table doesn't have. */
export function worded<V extends string, W>(words: Readonly<Record<V, W>>, value: string | null | undefined, unknown: W): W {
  return value != null && Object.prototype.hasOwnProperty.call(words, value) ? words[value as V] : unknown;
}

/** The last branch of a `switch` over a fixed list: the compiler fails here when the list has a value the switch
 *  doesn't handle (``value`` is then not `never`); at run time, a value this version doesn't know gets ``unknown``. */
export function unlisted<W>(value: never, unknown: W): W {
  void value;
  return unknown;
}
