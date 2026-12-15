document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-admin-panel-tablist]').forEach((tablist) => {
        const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
        const panels = Array.from(document.querySelectorAll('[data-admin-panel]'));
        const updateOrientation = () => {
            const orientation = window.matchMedia('(max-width: 767.98px)').matches
                ? 'horizontal'
                : 'vertical';
            tablist.setAttribute('aria-orientation', orientation);
        };
        updateOrientation();
        window.addEventListener('resize', updateOrientation);

        const activateTab = (activeTab, shouldFocus = false) => {
            const activePanelId = activeTab.getAttribute('aria-controls');
            tabs.forEach((tab) => {
                const isActive = tab === activeTab;
                tab.setAttribute('aria-selected', String(isActive));
                tab.tabIndex = isActive ? 0 : -1;
            });
            panels.forEach((panel) => {
                panel.hidden = panel.id !== activePanelId;
            });
            if (shouldFocus) activeTab.focus();
        };

        tabs.forEach((tab, index) => {
            tab.addEventListener('click', () => activateTab(tab));
            tab.addEventListener('keydown', (event) => {
                let nextIndex;
                if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
                    nextIndex = (index + 1) % tabs.length;
                } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
                    nextIndex = (index - 1 + tabs.length) % tabs.length;
                } else if (event.key === 'Home') {
                    nextIndex = 0;
                } else if (event.key === 'End') {
                    nextIndex = tabs.length - 1;
                } else {
                    return;
                }
                event.preventDefault();
                activateTab(tabs[nextIndex], true);
            });
        });
        activateTab(
            tabs.find((tab) => tab.getAttribute('aria-selected') === 'true') || tabs[0],
        );

        document.querySelectorAll('[data-admin-panel-open]').forEach((control) => {
            control.addEventListener('click', (event) => {
                const targetName = control.dataset.adminPanelOpen;
                const targetTab = tabs.find(
                    (tab) => tab.dataset.adminPanelTarget === targetName,
                );
                if (!targetTab) return;

                event.preventDefault();
                activateTab(targetTab);
                const focusTarget = control.dataset.adminFocus;
                if (focusTarget) document.querySelector(focusTarget)?.focus();
            });
        });
    });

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
