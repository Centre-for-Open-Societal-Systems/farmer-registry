import { createElement } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { WidgetProvider, WidgetRenderer, createWidgetStore, setValues } from '@openg2p/registry-widgets';
import { seededEnglishTranslation, widget } from './definitions';

const LABELS: Record<string, string> = {
    ID_CHANGED: 'ID_CHANGED',
    BAD_FORMAT: 'fayda_response_BAD_FORMAT',
    NIDP_ERROR: 'fayda_response_NIDP_ERROR',
    NO_STATUS: 'fayda_response_NO_STATUS',
};

const translate = (key: string) => {
    try {
        return seededEnglishTranslation(key);
    } catch {
        return key;
    }
};

afterEach(cleanup);

describe('Fayda response status', () => {
    it('shows a text for our own codes and the status words of NIDP as they are', () => {
        const config = widget('farmer_identity_verification', 'national_id_fayda_response');
        const registerId = String(config['widget-data-path']).split('.')[0];
        expect(config.widget).toBe('select');
        expect(config['widget-readonly']).toBe(true);
        expect(config['widget-data-source']?.options?.map((option: any) => option.value)).toEqual(Object.keys(LABELS));

        for (const code of [...Object.keys(LABELS), 'PROCESSED', 'REJECTED', 'FAILED', 'ANOTHER_STATUS']) {
            const store = createWidgetStore();
            const schemaData = { [registerId]: { fayda_response: code } };
            store.dispatch(setValues(schemaData as never));
            render(createElement(
                WidgetProvider as never,
                { store, schemaData, t: translate },
                createElement(WidgetRenderer as never, { config }),
            ));
            const expected = code in LABELS ? seededEnglishTranslation(LABELS[code]) : code;
            expect(screen.getByText(expected)).toBeTruthy();
            expect(store.getState().widget.values[registerId].fayda_response).toBe(code);
            cleanup();
        }
    });
});
