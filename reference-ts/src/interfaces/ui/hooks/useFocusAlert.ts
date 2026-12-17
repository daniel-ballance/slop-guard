/**
 * Isolated DOM focus bridge keeping external focus synchronization inside configured `hooks_paths`.
 */

import { useEffect, type RefObject } from "react";

/**
 * Move keyboard focus to an alert element whenever a non-empty error message appears.
 */
export function useFocusAlert(ref: RefObject<HTMLElement | null>, message: string | null): void {
  useEffect(() => {
    if (message !== null && ref.current !== null) {
      ref.current.focus();
    }
  }, [message, ref]);
}
