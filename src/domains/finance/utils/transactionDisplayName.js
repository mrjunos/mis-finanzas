const MODES = ['Uber', 'DiDi', 'Metro', 'Taxi', 'Bus', 'Moto', 'Transporte'];
const DESTINATIONS = ['Oficina', 'Terapia'];
const DISPLAY_NAMES = new Set([
    'Por identificar',
    ...MODES,
    ...MODES.flatMap(mode => DESTINATIONS.map(destination => `${mode} · ${destination}`)),
]);

export function transactionDisplayName(transaction) {
    const category = typeof transaction.category === 'string'
        ? transaction.category : transaction.category?.name;
    if (category === 'Transporte' && transaction.displayName != null) {
        return DISPLAY_NAMES.has(transaction.displayName)
            ? transaction.displayName : 'Por identificar';
    }
    return transaction.title || transaction.description || '';
}
