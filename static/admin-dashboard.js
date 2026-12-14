document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-admin-filter]').forEach((group) => {
        const rows = Array.from(group.querySelectorAll('[data-filter-row]'));
        const search = group.querySelector('[data-filter-search]');
        const status = group.querySelector('[data-filter-status]');
        const resultCount = group.querySelector('[data-result-count]');
        const emptyMessage = group.querySelector('[data-filter-empty]');

        const updateRows = () => {
            const query = search ? search.value.trim().toLocaleLowerCase() : '';
            const selectedStatus = status ? status.value : 'all';
            let visibleCount = 0;

            rows.forEach((row) => {
                const searchableText = (row.dataset.search || '').toLocaleLowerCase();
                const matchesQuery = !query || searchableText.includes(query);
                const matchesStatus = selectedStatus === 'all'
                    || row.dataset.status === selectedStatus;
                const visible = matchesQuery && matchesStatus;
                row.hidden = !visible;
                if (visible) visibleCount += 1;
            });

            if (resultCount) {
                resultCount.textContent = `Showing ${visibleCount} of ${rows.length}`;
            }
            if (emptyMessage) {
                emptyMessage.hidden = rows.length === 0 || visibleCount > 0;
            }
        };

        search?.addEventListener('input', updateRows);
        status?.addEventListener('change', updateRows);
        updateRows();
    });
});
