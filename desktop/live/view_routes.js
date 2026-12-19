(function () {
    'use strict';

    const sections = new Set([
        'collaboration',
        'network',
        'delivery',
        'dispatch',
        'queue',
        'activity',
        'run-watch',
    ]);

    function change(query, project, flows) {
        const nextQuery = {};
        const { section, layout, flow } = query;

        if (project !== '') {
            nextQuery.p = project;
        }
        if (sections.has(section)) {
            nextQuery.section = section;
        }
        if (layout === 'list') {
            nextQuery.layout = layout;
        }
        if (
            (nextQuery.section === undefined || nextQuery.section === 'collaboration') &&
            flows.some((row) => row.id === flow && (project === '' || row.project_id === project))
        ) {
            nextQuery.flow = flow;
        }
        if (nextQuery.section === 'network' && project !== '') {
            nextQuery.wp = project;
        }

        return nextQuery;
    }

    window.ViewRoutes = { change };
})();
