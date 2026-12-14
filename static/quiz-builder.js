(() => {
    const form = document.getElementById('quiz-builder');
    const questionList = document.getElementById('question-list');
    const questionTemplate = document.getElementById('question-template');
    const addButton = document.getElementById('add-question');

    if (!form || !questionList || !questionTemplate || !addButton) {
        return;
    }

    function refreshQuestions() {
        const questions = questionList.querySelectorAll('[data-question]');
        questions.forEach((question, index) => {
            const number = index + 1;
            const title = question.querySelector('[data-question-title]');
            const questionLabel = question.querySelector('[data-question-label]');
            const answerLabel = question.querySelector('[data-answer-label]');
            const questionInput = question.querySelector('textarea[name="question_text[]"]');
            const answerSelect = question.querySelector('select[name="correct_option[]"]');
            const removeButton = question.querySelector('[data-remove-question]');

            title.textContent = `Question ${number}`;
            questionLabel.htmlFor = `quiz-question-${number}`;
            questionInput.id = `quiz-question-${number}`;
            answerLabel.htmlFor = `quiz-answer-${number}`;
            answerSelect.id = `quiz-answer-${number}`;
            removeButton.hidden = questions.length === 1;

            question.querySelectorAll('input[name^="option_"]').forEach((input) => {
                const letter = input.name.match(/option_([a-d])/)[1].toUpperCase();
                const optionId = `quiz-question-${number}-option-${letter.toLowerCase()}`;
                input.id = optionId;
                input.previousElementSibling.htmlFor = optionId;
            });
        });

        addButton.disabled = questions.length >= 30;
    }

    addButton.addEventListener('click', () => {
        if (questionList.querySelectorAll('[data-question]').length >= 30) {
            return;
        }
        questionList.append(questionTemplate.content.cloneNode(true));
        refreshQuestions();
        questionList.lastElementChild.querySelector('textarea').focus();
    });

    questionList.addEventListener('click', (event) => {
        const removeButton = event.target.closest('[data-remove-question]');
        if (!removeButton || questionList.querySelectorAll('[data-question]').length <= 1) {
            return;
        }
        removeButton.closest('[data-question]').remove();
        refreshQuestions();
    });

    refreshQuestions();
})();
