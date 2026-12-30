import { setTouched } from '@openg2p/registry-widgets';
import { widgetConfig } from '../intake/widgetConfigs';

type DateStore = {
    dispatch: (action: unknown) => unknown;
    getState: () => { widget: { values?: Record<string, unknown>; errors?: Record<string, string[]> } };
};

const wrappedStores = new WeakSet<object>();
let listenersInstalled = false;

function sameMessages(a: unknown, b: unknown): boolean {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length &&
        a.every((message, index) => message === b[index]);
}

/**
 * Install before the widgets mount. A date outside the allowed range makes the package set the same error again on
 * every render, without end; an error the store already has is not set again. Remove both parts when the package
 * reads the year as typed and sets an error once.
 */
export function installDateEntry(store: DateStore): void {
    if (!wrappedStores.has(store)) {
        const original = store.dispatch.bind(store);
        store.dispatch = (action: unknown) => {
            const value = action as { type?: unknown; payload?: { widgetId?: unknown; errors?: unknown } };
            const id = value?.payload?.widgetId;
            if (value?.type === 'widget/setError' && typeof id === 'string') {
                const current = store.getState().widget.errors?.[id];
                if (sameMessages(current, value.payload?.errors)) return action;
            }
            return original(action);
        };
        wrappedStores.add(store);
    }
    if (listenersInstalled || typeof document === 'undefined') return;
    listenersInstalled = true;
    document.addEventListener('input', holdPartialYear, true);
    document.addEventListener('change', holdPartialYear, true);
    document.addEventListener('focusout', clearPartialYear, true);
}

// A date box reports a date after every digit of the year: 0001, 0019, 0198, 1985. The package reads 0001 as
// 1901 and writes it back into the box, so the browser starts the year again with the next digit. The page does
// not see the date before the year has four digits; a year left unfinished empties the box.
function hasUnfinishedYear(input: HTMLInputElement): boolean {
    return /^0\d{3}-/.test(input.value);
}

function dateBox(event: Event): HTMLInputElement | null {
    const target = event.target;
    return target instanceof HTMLInputElement && target.type === 'date' ? target : null;
}

function holdPartialYear(event: Event): void {
    const input = dateBox(event);
    if (input && hasUnfinishedYear(input)) event.stopImmediatePropagation();
}

function clearPartialYear(event: Event): void {
    const input = dateBox(event);
    if (!input || !hasUnfinishedYear(input)) return;
    // The prototype's setter, as a user's change: React keeps its own on the box to notice what the page wrote.
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '');
    input.dispatchEvent(new Event('input', { bubbles: true }));
}

/** Stop a save when a date field in its own UI scope already has an error. */
export function blockDateErrors(event: Event, store: DateStore, scope: Element): boolean {
    const visibleIds = new Set(Array.from(scope.querySelectorAll<HTMLElement>('[data-widget-id]'))
        .map((element) => element.dataset.widgetId).filter((id): id is string => !!id));
    const invalidId = Object.entries(store.getState().widget.errors ?? {}).find(([id, errors]) =>
        errors.length > 0 && visibleIds.has(id) && widgetConfig(id)?.widget === 'date')?.[0];
    if (!invalidId) return false;
    store.dispatch(setTouched({ widgetId: invalidId, touched: true }));
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    const field = Array.from(scope.querySelectorAll<HTMLElement>('[data-widget-id]'))
        .find((element) => element.dataset.widgetId === invalidId);
    field?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    field?.querySelector<HTMLElement>('input, select, textarea, button')?.focus({ preventScroll: true });
    return true;
}
