import approvedNames from './finance-display-names.json';

const DISPLAY_NAMES = new Set(approvedNames);

export function transactionDisplayName(transaction) {
    if (transaction.displayName != null) {
        return DISPLAY_NAMES.has(transaction.displayName)
            ? transaction.displayName : 'Por identificar';
    }
    return transaction.title || transaction.description || '';
}
