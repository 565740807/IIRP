/**
 * Formatters made once per language and options: making one takes tens of microseconds, far more
 * than formatting with it, and a page formats thousands of numbers and days.
 */
function kept<O, F>(make: (locale: string, options: O) => F) {
  const made = new Map<string, F>();
  return (locale: string, options: O): F => {
    const key = `${locale} ${JSON.stringify(options)}`;
    let format = made.get(key);
    if (!format) made.set(key, format = make(locale, options));
    return format;
  };
}

export const numberFormat = kept((locale, options: Intl.NumberFormatOptions) =>
  new Intl.NumberFormat(locale, options));

/** ``timeZone`` is required: a kept formatter would not follow a change of the reader's own. */
export const dateFormat = kept((locale, options: Intl.DateTimeFormatOptions & { timeZone: string }) =>
  new Intl.DateTimeFormat(locale, options));
