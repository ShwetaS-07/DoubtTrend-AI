document.addEventListener('DOMContentLoaded', () => {
    const panels = Array.from(document.querySelectorAll('[data-admin-panel]'));
    const validPanelNames = new Set(panels.map((panel) => panel.dataset.adminPanel));
    const getPanelName = (panelName) => (
        validPanelNames.has(panelName) ? panelName : 'overview'
    );
    const activatePanel = (panelName) => {
        const activePanelName = getPanelName(panelName);
        panels.forEach((panel) => {
            panel.hidden = panel.dataset.adminPanel !== activePanelName;
        });
    };
    const initialPanel = getPanelName(window.history.state?.adminPanel);

    window.history.replaceState(
        { ...window.history.state, adminPanel: initialPanel },
        '',
        window.location.href,
    );
    activatePanel(initialPanel);

    window.addEventListener('popstate', (event) => {
        activatePanel(getPanelName(event.state?.adminPanel));
    });

    document.querySelectorAll('[data-admin-panel-open]').forEach((control) => {
        control.addEventListener('click', (event) => {
            const targetName = control.dataset.adminPanelOpen;
            if (!panels.some((panel) => panel.dataset.adminPanel === targetName)) return;

            event.preventDefault();
            activatePanel(targetName);
            window.history.pushState(
                { ...window.history.state, adminPanel: targetName },
                '',
                window.location.href,
            );
            const roleFilter = control.dataset.adminRoleFilter;
            if (roleFilter) {
                const roleSelect = document.querySelector('[data-filter-role]');
                if (roleSelect) {
                    roleSelect.value = roleFilter;
                    roleSelect.dispatchEvent(new Event('change', { bubbles: true }));
                }
            }
            const focusTarget = control.dataset.adminFocus;
            if (focusTarget) document.querySelector(focusTarget)?.focus();
        });
    });

    document.querySelectorAll('[data-admin-filter]').forEach((group) => {
        const rows = Array.from(group.querySelectorAll('[data-filter-row]'));
        const search = group.querySelector('[data-filter-search]');
        const status = group.querySelector('[data-filter-status]');
        const role = group.querySelector('[data-filter-role]');
        const resultCount = group.querySelector('[data-result-count]');
        const emptyMessage = group.querySelector('[data-filter-empty]');

        const updateRows = () => {
            const query = search ? search.value.trim().toLocaleLowerCase() : '';
            const selectedStatus = status ? status.value : 'all';
            const selectedRole = role ? role.value : 'all';
            let visibleCount = 0;

            rows.forEach((row) => {
                const searchableText = (row.dataset.search || '').toLocaleLowerCase();
                const matchesQuery = !query || searchableText.includes(query);
                const matchesStatus = selectedStatus === 'all'
                    || row.dataset.status === selectedStatus;
                const matchesRole = selectedRole === 'all'
                    || row.dataset.accountRole === selectedRole;
                const visible = matchesQuery && matchesStatus && matchesRole;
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
        role?.addEventListener('change', updateRows);
        updateRows();
    });
});
