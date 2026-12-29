import { createElement } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { WidgetProvider, WidgetRenderer, createWidgetStore, setValues } from '@openg2p/registry-widgets';
import { seededEnglishTranslation, widget } from './definitions';

const RESPONSE_CODES = [
    'ID_CHANGED', 'BAD_FORMAT', 'NIDP_ERROR', 'NO_STATUS', 'PROCESSING', 'PROCESSED', 'REJECTED', 'FAILED',
];

const translate = (key: string) => {
    try {
        return seededEnglishTranslation(key);
    } catch {
        return key;
    }
};

afterEach(cleanup);

describe('Fayda response status', () => {
    it('translates ID_CHANGED and leaves NIDP status codes unchanged', () => {
        const config = widget('farmer_identity_verification', 'national_id_fayda_response');
        const registerId = String(config['widget-data-path']).split('.')[0];
        expect(config.widget).toBe('select');
        expect(config['widget-readonly']).toBe(true);
        expect(config['widget-data-source']?.options?.map((option: any) => option.value)).toEqual(RESPONSE_CODES);

        for (const code of [...RESPONSE_CODES, 'UNRECOGNIZED_NIDP_STATUS']) {
            const store = createWidgetStore();
            const schemaData = { [registerId]: { fayda_response: code } };
            store.dispatch(setValues(schemaData as never));
            render(createElement(
                WidgetProvider as never,
                { store, schemaData, t: translate },
                createElement(WidgetRenderer as never, { config }),
            ));
            const expected = code === 'ID_CHANGED' ? seededEnglishTranslation('ID_CHANGED') : code;
            expect(screen.getByText(expected)).toBeTruthy();
            expect(store.getState().widget.values[registerId].fayda_response).toBe(code);
            cleanup();
        }
    });
});
