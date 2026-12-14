(() => {
    const launcher = document.getElementById('chat-launcher');
    const panel = document.getElementById('chat-panel');
    const closeButton = document.getElementById('chat-close');
    const form = document.getElementById('chat-form');
    const input = document.getElementById('chat-input');
    const sendButton = document.getElementById('chat-send');
    const messages = document.getElementById('chat-messages');

    if (!launcher || !panel || !closeButton || !form || !input || !sendButton || !messages) {
        return;
    }

    function setOpen(isOpen) {
        panel.classList.toggle('is-open', isOpen);
        panel.setAttribute('aria-hidden', String(!isOpen));
        launcher.setAttribute('aria-expanded', String(isOpen));
        launcher.hidden = isOpen;
        if (isOpen) {
            input.focus();
        }
    }

    function appendMessage(text, className) {
        const message = document.createElement('div');
        message.className = `chat-message ${className}`;
        message.textContent = text;
        messages.append(message);
        messages.scrollTop = messages.scrollHeight;
        return message;
    }

    function appendSources(message, sources) {
        for (const source of sources) {
            const wrapper = document.createElement('div');
            wrapper.className = 'chat-source';

            const title = document.createElement('span');
            title.className = 'chat-source-title';
            title.textContent = source.title;

            const excerpt = document.createElement('span');
            excerpt.textContent = source.text;

            wrapper.append(title, excerpt);
            message.append(wrapper);
        }
        messages.scrollTop = messages.scrollHeight;
    }

    async function sendAction(path, payload) {
        const response = await fetch(path, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content,
            },
            body: JSON.stringify(payload),
        });
        const result = await response.json();
        if (!response.ok) {
            throw new Error(result.error || 'Your response could not be saved.');
        }
        return result;
    }

    function appendLearningFeedback(message, result) {
        if (!result.feedback_id) {
            return;
        }

        if (result.practice) {
            const practice = document.createElement('div');
            practice.className = 'chat-source chat-practice';
            const heading = document.createElement('strong');
            heading.textContent = 'Quick check: ' + result.practice.text;
            practice.append(heading);

            const choices = document.createElement('div');
            choices.className = 'chat-practice-choices';
            const outcome = document.createElement('div');
            outcome.className = 'chat-practice-outcome';
            for (const [letter, optionText] of Object.entries(result.practice.options)) {
                const option = document.createElement('button');
                option.type = 'button';
                option.className = 'chat-practice-option';
                option.textContent = `${letter}. ${optionText}`;
                option.addEventListener('click', async () => {
                    for (const choice of choices.querySelectorAll('button')) {
                        choice.disabled = true;
                    }
                    try {
                        const answerResult = await sendAction('/chat/teach-back', {
                            feedback_id: result.feedback_id,
                            answer: letter,
                        });
                        outcome.textContent = answerResult.message;
                    } catch (error) {
                        outcome.textContent = error.message;
                        for (const choice of choices.querySelectorAll('button')) {
                            choice.disabled = false;
                        }
                    }
                });
                choices.append(option);
            }
            practice.append(choices, outcome);
            message.append(practice);
        }

        const feedback = document.createElement('div');
        feedback.className = 'chat-source chat-help-feedback';
        const prompt = document.createElement('span');
        prompt.textContent = 'Did this explanation help?';
        feedback.append(prompt);
        const outcome = document.createElement('span');
        outcome.className = 'chat-feedback-outcome';
        feedback.append(outcome);

        for (const [label, helped] of [['Yes', true], ['Not yet', false]]) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'chat-feedback-option';
            button.textContent = label;
            button.addEventListener('click', async () => {
                for (const choice of feedback.querySelectorAll('button')) {
                    choice.disabled = true;
                }
                try {
                    const saved = await sendAction('/chat/feedback', {
                        feedback_id: result.feedback_id,
                        helped,
                    });
                    outcome.textContent = saved.message;
                } catch (error) {
                    outcome.textContent = error.message;
                    for (const choice of feedback.querySelectorAll('button')) {
                        choice.disabled = false;
                    }
                }
            });
            feedback.append(button);
        }
        message.append(feedback);
        messages.scrollTop = messages.scrollHeight;
    }

    launcher.addEventListener('click', () => setOpen(!panel.classList.contains('is-open')));
    closeButton.addEventListener('click', () => setOpen(false));

    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && panel.classList.contains('is-open')) {
            setOpen(false);
            launcher.focus();
        }
    });

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question) {
            return;
        }

        appendMessage(question, 'user-message');
        input.value = '';
        sendButton.disabled = true;
        const pendingMessage = appendMessage('Searching the class notes...', 'bot-message');

        try {
            const response = await fetch('/chat', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content,
                },
                body: JSON.stringify({ message: question }),
            });
            const result = await response.json();
            pendingMessage.textContent = result.answer || result.error || 'Sorry, I could not search the notes right now.';
            if (response.ok && result.sources) {
                appendSources(pendingMessage, result.sources);
                appendLearningFeedback(pendingMessage, result);
            }
        } catch {
            pendingMessage.textContent = 'I could not connect to the notes right now. Please try again.';
        } finally {
            sendButton.disabled = false;
            messages.scrollTop = messages.scrollHeight;
            input.focus();
        }
    });
})();
