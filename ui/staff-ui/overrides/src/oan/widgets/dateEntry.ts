import { getWidgetValue, setError, setTouched } from '@openg2p/registry-widgets';
import { widgetConfig } from '../intake/widgetConfigs';

type DateStore = {
    dispatch: (action: unknown) => unknown;
    getState: () => { widget: { values?: Record<string, unknown>; errors?: Record<string, string[]> } };
};
type Entry = { store: DateStore; message: string };

const defaultMessage = 'Enter the full date';
const wrappedStores = new WeakSet<object>();
const stores = new Map<DateStore, Entry>();
const roots = new Map<Element, Entry>();
const unfinished = new WeakSet<HTMLInputElement>();
let listenersInstalled = false;

function sameMessages(a: unknown, b: unknown): boolean {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length &&
        a.every((message, index) => message === b[index]);
}

export function installDateEntry(store: DateStore, root?: Element, message = defaultMessage): void {
    const entry = { store, message };
    stores.set(store, entry);
    if (root) {
        stores.delete(store);
        roots.set(root, entry);
        root.setAttribute('data-oan-date-store', '');
    }
    if (!wrappedStores.has(store)) {
        const original = store.dispatch.bind(store);
        store.dispatch = (action: unknown) => {
            const value = action as { type?: unknown; payload?: { widgetId?: unknown; errors?: unknown } };
            const id = value?.payload?.widgetId;
            if (value?.type === 'widget/setError' && typeof id === 'string' &&
                sameMessages(store.getState().widget.errors?.[id], value.payload?.errors)) return action;
            return original(action);
        };
        wrappedStores.add(store);
    }
    if (listenersInstalled || typeof document === 'undefined') return;
    listenersInstalled = true;
    document.addEventListener('input', holdUnfinished, true);
    document.addEventListener('change', holdUnfinished, true);
    document.addEventListener('focusout', reportUnfinished, true);
}

function dateBox(event: Event): HTMLInputElement | null {
    const target = event.target;
    return target instanceof HTMLInputElement && target.type === 'date' ? target : null;
}

function isUnfinished(input: HTMLInputElement): boolean {
    return /^0\d{3}-/.test(input.value) || (input.value === '' && input.validity.badInput);
}

function entryFor(node: Element): Entry | undefined {
    for (const root of roots.keys()) if (!root.isConnected) roots.delete(root);
    const local = node.closest('[data-oan-date-store]');
    if (local && roots.has(local)) return roots.get(local);
    for (let ancestor: Element | null = node; ancestor; ancestor = ancestor.parentElement) {
        const id = (ancestor as HTMLElement).dataset.widgetId;
        if (!id) continue;
        const matches = [...roots.entries()].filter(([root]) =>
            [...root.querySelectorAll<HTMLElement>('[data-widget-id]')].some((field) => field.dataset.widgetId === id));
        if (matches.length === 1) return matches[0][1];
    }
    if (roots.size === 1) return roots.values().next().value;
    return roots.size === 0 && stores.size === 1 ? stores.values().next().value : undefined;
}

function widgetId(input: HTMLInputElement): string | undefined {
    return input.closest<HTMLElement>('[data-widget-id]')?.dataset.widgetId;
}

function restoreInput(input: HTMLInputElement, entry: Entry): void {
    const id = widgetId(input);
    if (!id) return;
    const config = widgetConfig(id);
    const path = config?.['widget-data-path'];
    const saved = typeof path === 'string' ? getWidgetValue(entry.store.getState().widget.values ?? {}, path as never, id) : undefined;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
    setter?.call(input, typeof saved === 'string' ? saved : '');
}

function showFullDate(input: HTMLInputElement, entry = entryFor(input)): void {
    const id = widgetId(input);
    if (entry && id) {
        entry.store.dispatch(setTouched({ widgetId: id, touched: true }));
        entry.store.dispatch(setError({ widgetId: id, errors: [entry.message] }));
        restoreInput(input, entry);
    }
}

function clearFullDate(entry: Entry | undefined, id: string | undefined): void {
    if (!entry || !id || !sameMessages(entry.store.getState().widget.errors?.[id], [entry.message])) return;
    entry.store.dispatch(setError({ widgetId: id, errors: [] }));
}

function holdUnfinished(event: Event): void {
    const input = dateBox(event);
    if (!input) return;
    if (isUnfinished(input)) {
        unfinished.add(input);
        event.stopImmediatePropagation();
        return;
    }
    unfinished.delete(input);
    clearFullDate(entryFor(input), widgetId(input));
}

function reportUnfinished(event: Event): void {
    const input = dateBox(event);
    if (!input || !isUnfinished(input)) return;
    unfinished.add(input);
    showFullDate(input);
    event.stopImmediatePropagation();
}

/** Stop one save for an unfinished field; retain the package's existing range recheck behavior. */
export function blockDateErrors(event: Event, store: DateStore, scope: Element): boolean {
    const errorsOf = (id: string) => store.getState().widget.errors?.[id] ?? [];
    const before = document.activeElement;
    for (const field of Array.from(scope.querySelectorAll<HTMLElement>('[data-widget-id]'))) {
        const id = field.dataset.widgetId ?? '';
        if (widgetConfig(id)?.widget !== 'date') continue;
        const input = field.querySelector<HTMLInputElement>('input[type="date"]');
        if (!input || input.disabled || input.readOnly) continue;
        if (isUnfinished(input) || unfinished.has(input)) {
            unfinished.delete(input);
            const entry = stores.get(store) ?? { store, message: defaultMessage };
            showFullDate(input, entry);
            event.preventDefault();
            event.stopImmediatePropagation();
            field.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
            input.focus({ preventScroll: true });
            return true;
        }
        if (!errorsOf(id).length || !input.value) continue;
        input.focus({ preventScroll: true });
        input.blur();
        if (!errorsOf(id).length) continue;
        event.preventDefault();
        event.stopImmediatePropagation();
        field.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
        input.focus({ preventScroll: true });
        return true;
    }
    if (before instanceof HTMLElement && before !== document.activeElement) before.focus({ preventScroll: true });
    return false;
}
