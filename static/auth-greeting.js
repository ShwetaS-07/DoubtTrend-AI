(() => {
    const usernameInput = document.getElementById('username');
    const greeting = document.getElementById('auth-title');
    const greetingLabel = document.getElementById('auth-greeting-label');

    if (!usernameInput || !greeting || !greetingLabel) {
        return;
    }

    const returningCookie = document.cookie
        .split('; ')
        .find((cookie) => cookie.startsWith('doubttrend_returning='));
    if (!returningCookie) {
        return;
    }

    let returningUsername;
    try {
        returningUsername = decodeURIComponent(returningCookie.split('=').slice(1).join('='));
    } catch {
        return;
    }

    function updateGreeting() {
        const isReturning = usernameInput.value.trim().toLocaleLowerCase() === returningUsername;
        greeting.textContent = isReturning ? 'Welcome back' : 'Welcome';
        greetingLabel.textContent = isReturning ? 'WELCOME BACK' : 'WELCOME';
    }

    usernameInput.addEventListener('input', updateGreeting);
    usernameInput.addEventListener('change', updateGreeting);
})();
