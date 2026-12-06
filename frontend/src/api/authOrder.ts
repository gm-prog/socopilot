/**
 * The total order of the authentication events of one origin.
 *
 * Why this module exists
 * ----------------------
 * The tabs of one origin exchange authentication events ("a login happened",
 * "the session ended", "a token was renewed") and have to agree on which of
 * them is the newest.  A "newest intent wins" rule needs a comparison that
 * is
 *
 * * **total** -- two events are always comparable, even when they carry the
 *   same counter;
 * * **deterministic** -- every tab that observes the same events reaches the
 *   same conclusion, independently of the order in which the events arrive;
 * * **causally sound** -- an event that was created later is never mistaken
 *   for an older one.
 *
 * Neither half of the obvious solution is sufficient on its own:
 *
 * * A **shared counter** is globally comparable, but `localStorage` has no
 *   atomic increment.  Two tabs that allocate at the same time get the same
 *   number, and a receiver that only compares the numbers cannot order the
 *   two events.  That ambiguity is the bug this module removes.
 * * A **timestamp** is not a logical clock: the wall clock can jump, two
 *   events can carry the same millisecond, and a timestamp says nothing
 *   about causality.
 *
 * The key is therefore a *pair*:
 *
 *     (sequence, origin)
 *
 * `sequence` comes from a shared counter that is only ever raised -- never
 * lowered, and never reused inside a tab -- so it orders events across tabs
 * as long as the tabs can allocate.  `origin` is the unique id of the tab
 * that created the event, so two events that raced for the same sequence
 * number are still ordered: the tie-break is a pure function of the two
 * events, and every tab breaks the tie the same way.
 *
 * The module is deliberately free of any dependency on the authentication
 * state: it only knows about counters and about the comparison.
 */

/**
 * The `localStorage` entry that holds the shared sequence counter.
 *
 * It is owned by SOCoPilot and is therefore removed when the session
 * expires.
 */
export const AUTH_SEQUENCE_KEY = "socopilot_auth_sequence";

const isBrowser = typeof window !== "undefined";

/**
 * Identifies this tab.
 *
 * A tab has to be able to tell its own events from the ones of another tab:
 * its own commit is already applied here, while a foreign commit has to be
 * reconciled with the canonical state.
 */
const TAB_ORIGIN = `tab-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;

/** The identity of this tab, as it appears in the broadcast messages. */
export function getAuthTabOrigin(): string {
  return TAB_ORIGIN;
}

/**
 * A position in the total order of the authentication events of one origin.
 *
 * The pair is compared lexicographically: the sequence first, the origin
 * second.  The origin is unique per tab, so the pair is a total order over
 * the events of one origin.
 */
export interface AuthOrderKey {
  /** The shared counter value the event was created with. */
  readonly sequence: number;
  /** The tab that created the event. */
  readonly origin: string;
}

/**
 * Compare two positions in the total order.
 *
 * @returns a negative number when `a` is older than `b`, a positive number
 * when `a` is newer than `b`, and `0` when both describe the same event.
 */
export function compareAuthOrder(a: AuthOrderKey, b: AuthOrderKey): number {
  if (a.sequence !== b.sequence) {
    return a.sequence < b.sequence ? -1 : 1;
  }
  if (a.origin === b.origin) {
    return 0;
  }
  return a.origin < b.origin ? -1 : 1;
}

/**
 * The newest sequence this tab has used.
 *
 * The shared counter in `localStorage` can disappear -- the whole storage is
 * wiped when the session expires -- but the ordering of the events must not
 * go backwards while that happens, so the tab keeps its own high-water mark.
 */
let localSequence = 0;

function readSharedSequence(): number {
  if (!isBrowser) return 0;
  try {
    const raw = window.localStorage.getItem(AUTH_SEQUENCE_KEY);
    const parsed = raw ? Number.parseInt(raw, 10) : 0;
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  } catch {
    return 0;
  }
}

/** The newest authentication sequence of this origin. */
export function getAuthSequence(): number {
  return Math.max(readSharedSequence(), localSequence);
}

/**
 * Remember a sequence that this tab has seen.
 *
 * The shared counter can be wiped -- the session expiry removes it -- and
 * the order of the events must not go backwards while that happens.  The
 * tab therefore keeps a high-water mark of every sequence it has observed,
 * not only of the ones it allocated itself.
 */
export function observeAuthSequence(sequence: number): void {
  if (Number.isFinite(sequence) && sequence > localSequence) {
    localSequence = sequence;
  }
}

/**
 * Reserve the next position in the total order.
 *
 * The allocation is *monotone*: the sequence never decreases and is never
 * reused inside this tab, even when the shared counter was reset by another
 * tab.  The write to the shared counter is a raise, not a read-modify-write
 * cycle: two tabs can still end up with the same number, and the origin
 * tie-break orders those events deterministically.
 */
export function allocateAuthOrder(): AuthOrderKey {
  const sequence = getAuthSequence() + 1;
  localSequence = sequence;
  if (isBrowser) {
    try {
      window.localStorage.setItem(AUTH_SEQUENCE_KEY, String(sequence));
    } catch {
      // ignore storage failures
    }
  }
  return { sequence, origin: TAB_ORIGIN };
}

/**
 * Test-only helper: forget the local high-water mark so that a test file
 * starts from a known state.
 */
export function __resetAuthOrderForTests(): void {
  localSequence = 0;
}
