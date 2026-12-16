import { describe, expect, it } from 'vitest';
import { transactionDisplayName } from './transactionDisplayName';

describe('stored transaction display name', () => {
    it('displays the stored name verbatim, not the private title', () => {
        const transaction = { category: { name: 'Transporte' }, title: 'Transferencia' };
        expect(transactionDisplayName({ ...transaction, displayName: 'Transporte · Oficina' }))
            .toBe('Transporte · Oficina');
        expect(transactionDisplayName({ ...transaction, displayName: 'DiDi · Oficina' })).toBe('DiDi · Oficina');
        expect(transactionDisplayName({ ...transaction, displayName: 'Metro · Terapia' }))
            .toBe('Metro · Terapia');
    });
    it('does not show invalid stored labels or alter unseeded transactions', () => {
        expect(transactionDisplayName({ category: 'Transporte', displayName: 'Uber · 3110000000' }))
            .toBe('Por identificar');
        expect(transactionDisplayName({ category: 'Transporte', title: 'Metro' })).toBe('Metro');
        expect(transactionDisplayName({ category: 'Comida', title: 'Old source', displayName: 'Almuerzo' }))
            .toBe('Almuerzo');
    });
});
