(function () {
    try {
        var saved = window.localStorage.getItem('rpCutTheme');
        var theme = saved === 'light' ? 'light' : 'dark';
        document.documentElement.dataset.theme = theme;
        var meta = document.querySelector('meta[name="theme-color"]');
        if (meta) meta.setAttribute('content', theme === 'light' ? '#F9F9F9' : '#0F0F0F');
    } catch (err) {
        document.documentElement.dataset.theme = 'dark';
    }
})();
