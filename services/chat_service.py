import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ml import classifier
from models import LearningFeedback, Quiz, TeacherNote, db
from services.access_service import student_scope_filter

CASUAL_PATTERN = (
    r'(?:ok|okay|sure|alright|all right|yep|yeah|yup|yes|nope|nah|no|cool|nice|great|'
    r'perfect|got it|i see|makes sense|sounds good|of course|no worries|no problem)'
    r'(?: (?:sure|okay|ok|yeah|yep|yup|then|please|thanks|thank you|that s fine|'
    r'i understand|i got it))?'
)

CONVERSATIONAL_REPLIES = (
    (
        r'\b(i don t understand|i do not understand|i m confused|i am confused|'
        r'that is confusing|this is confusing|what do you mean|i don t get it|i do not get it)\b',
        'No worries—let’s take it one step at a time. Tell me which part is confusing.',
    ),
    (
        r'\b(can you repeat that|could you repeat that|say that again|repeat that|'
        r'can you explain again|please explain again)\b',
        'Of course! Send me the topic or question again.',
    ),
    (
        r'\b(tell me more|go on|continue|and then|what happened next)\b',
        'Sure! Tell me which part you’d like to hear more about.',
    ),
    (
        r'\b(thank you so much|thanks a lot|many thanks|thanks|thank you|thank u|cheers|ta)\b',
        'You’re welcome! Let me know if you’d like help with anything else.',
    ),
    (
        r'\b(bye|goodbye|see you|see ya|catch you later|talk to you later|good night)\b',
        'See you later! I’ll be here whenever you want to chat.',
    ),
    (
        r'\b(hi|hello|hey|hiya|howdy|namaskar|hola|greetings)\b|'
        r'\b(good morning|good afternoon|good evening|good day)\b|'
        r"\bwhat'?s up\b|\bhow'?s it going\b",
        'Hi! What would you like to chat about?',
    ),
    (
        r'\bhow are you\b|\bhow have you been\b|\bare you (okay|ok|well)\b',
        "I’m doing well, thanks for asking! How are you?",
    ),
    (
        r"\b(i'?m|i am|i feel|feeling)\s+(good|great|fine|okay|ok|happy|excited|well)\b",
        'That’s lovely to hear! What’s been going well?',
    ),
    (
        r"\b(i'?m|i am|i feel|feeling)\s+(sad|down|upset|worried|stressed|tired|bored|not good|not okay|not ok)\b",
        'I’m sorry you’re having a tough moment. Want to tell me a little more, or would a light study question or joke help take your mind off it?',
    ),
    (
        r"\b(who are you|what are you|what is your name|what'?s your name)\b",
        'I’m your DoubtTrend study helper. I can chat and answer questions from uploaded documents.',
    ),
    (
        r'\b(what can you do|how can you help|what do you do|help me)\b',
        'I can have a friendly chat and answer study questions from uploaded documents.',
    ),
    (
        r'\b(tell me a joke|make me laugh|joke please)\b',
        'Why did the student eat their homework? The teacher said it was a piece of cake! Want another one?',
    ),
    (
        r'\b(weather|forecast|temperature today|rain today|sunny today)\b',
        'I can’t check live weather, but I can still chat with you.',
    ),
)

STOP_WORDS = {
    'about', 'after', 'again', 'also', 'and', 'are', 'because', 'been', 'being',
    'between', 'can', 'could', 'does', 'explain', 'for', 'from', 'have', 'help',
    'how', 'into', 'its', 'just', 'more', 'not', 'please', 'show', 'some', 'that',
    'the', 'their', 'them', 'then', 'there', 'these', 'they', 'this', 'those',
    'through', 'what', 'when', 'where', 'which', 'while', 'with', 'would', 'you',
    'your',
}

PAGE_MARKER_PATTERN = re.compile(r'\[Page\s+(\d+)\]')
SENTENCE_PATTERN = re.compile(r'[^.!?]+(?:[.!?]+|$)')
WORD_PATTERN = re.compile(r'[a-z0-9]+')
MAX_ANSWER_WORDS = 500
NUMBERED_ITEM_PATTERN = re.compile(
    r'(?:^|\s)(\d+)\.\s+(.+?)'
    r'(?=(?:\s+\d+\.\s+)|(?:\s+\d+(?:\.\d+)+\s+)|$)',
    re.DOTALL,
)


def _normalized_text(text):
    return re.sub(r'\s+', ' ', text.casefold()).strip()


def _split_sentences(text):
    return [
        sentence.strip()
        for sentence in SENTENCE_PATTERN.findall(text)
        if sentence.strip()
    ]


def _stem_word(word):
    if len(word) > 5 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 5 and word.endswith('ing'):
        return word[:-3]
    if len(word) > 4 and word.endswith('ed'):
        return word[:-2]
    if len(word) > 4 and word.endswith('s') and not word.endswith('ss'):
        return word[:-1]
    return word


def _stem_terms(words):
    return {_stem_word(word) for word in words}


def _semantic_similarity(query_text, candidate_text):
    """Compare a question and document text using word and character TF-IDF."""
    documents = [query_text, candidate_text]
    word_vectorizer = TfidfVectorizer(
        ngram_range=(1, 2),
        stop_words='english',
        sublinear_tf=True,
    )
    word_matrix = word_vectorizer.fit_transform(documents)
    word_score = cosine_similarity(word_matrix[0:1], word_matrix[1:])[0][0]

    char_vectorizer = TfidfVectorizer(
        analyzer='char_wb',
        ngram_range=(3, 5),
        sublinear_tf=True,
    )
    char_matrix = char_vectorizer.fit_transform(documents)
    char_score = cosine_similarity(char_matrix[0:1], char_matrix[1:])[0][0]
    return (word_score * 0.70) + (char_score * 0.30)


def match_conversational_reply(normalized_question):
    """Return a canned conversational reply if the message is small talk, else None."""
    casual_text = re.sub(r'[^a-z0-9\s]', ' ', normalized_question)
    casual_text = re.sub(r'\s+', ' ', casual_text).strip()
    if re.fullmatch(CASUAL_PATTERN, casual_text):
        return 'Sounds good! What would you like to chat about or learn today?'

    for pattern, answer in CONVERSATIONAL_REPLIES:
        if re.search(pattern, normalized_question):
            return answer
    return None


def _section_chunks(text, page=None):
    """Split document text into overlapping three-sentence chunks."""
    sentences = _split_sentences(text)
    chunks = []
    for start in range(0, max(1, len(sentences) - 2)):
        chunk = ' '.join(sentences[start:start + 3]).strip()
        if chunk:
            chunks.append({'text': chunk, 'page': page})
    return chunks


def _note_chunks(content):
    """Return page-aware chunks from PDF text or paragraph chunks from TXT text."""
    chunks = []
    marker_matches = list(PAGE_MARKER_PATTERN.finditer(content))
    if marker_matches:
        for index, match in enumerate(marker_matches):
            page = int(match.group(1))
            section_end = (
                marker_matches[index + 1].start()
                if index + 1 < len(marker_matches)
                else len(content)
            )
            section = content[match.end():section_end].strip()
            if section:
                chunks.extend(_section_chunks(section, page))
    else:
        for paragraph in re.split(r'\n\s*\n', content):
            paragraph = paragraph.strip()
            if paragraph:
                chunks.extend(_section_chunks(paragraph))
    return chunks


def rank_note_passages(question_text, question_words, notes, max_sources=3):
    """Rank document chunks by semantic similarity and term coverage."""
    candidates = []
    for note in notes:
        for chunk in _note_chunks(note['content']):
            candidates.append({
                'title': note['title'],
                'text': chunk['text'],
                'page': chunk['page'],
            })

    if not candidates:
        return []

    query_text = _normalized_text(question_text)
    query_terms = _stem_terms(question_words)
    list_query = _question_intent(question_text) == 'list'

    if list_query:
        full_page_candidates = []
        for note in notes:
            marker_matches = list(PAGE_MARKER_PATTERN.finditer(note['content']))
            if marker_matches:
                for index, match in enumerate(marker_matches):
                    page = int(match.group(1))
                    section_end = (
                        marker_matches[index + 1].start()
                        if index + 1 < len(marker_matches)
                        else len(note['content'])
                    )
                    page_text = note['content'][match.end():section_end].strip()
                    if (
                        query_text in _normalized_text(page_text)
                        and _extract_numbered_items(page_text)
                    ):
                        full_page_candidates.append({
                            'title': note['title'],
                            'text': page_text,
                            'page': page,
                        })
            elif (
                query_text in _normalized_text(note['content'])
                and _extract_numbered_items(note['content'])
            ):
                full_page_candidates.append({
                    'title': note['title'],
                    'text': note['content'],
                    'page': None,
                })
        if full_page_candidates:
            return full_page_candidates[:max_sources]

        exact_candidates = [
            candidate
            for candidate in candidates
            if query_text in _normalized_text(candidate['text'])
            and _extract_numbered_items(candidate['text'])
        ]
        if exact_candidates:
            exact_candidate = exact_candidates[0]
            same_page = [
                candidate
                for candidate in candidates
                if candidate['title'] == exact_candidate['title']
                and candidate['page'] == exact_candidate['page']
            ]
            results = []
            seen = set()
            for candidate in same_page:
                normalized = _normalized_text(candidate['text'])
                if normalized in seen:
                    continue
                seen.add(normalized)
                results.append(candidate)
                if len(results) == 10:
                    break
            return results

    ranked = []
    for candidate in candidates:
        candidate_terms = set(WORD_PATTERN.findall(candidate['text'].casefold()))
        matches = query_terms.intersection(_stem_terms(candidate_terms))
        coverage = len(matches) / len(query_terms)
        exact_phrase = query_text in _normalized_text(candidate['text'])
        similarity = _semantic_similarity(query_text, candidate['text'])
        if coverage < 0.5 and not exact_phrase and similarity < 0.18:
            continue
        term_density = len(matches) / max(len(candidate_terms), 1)
        score = (
            (similarity * 0.45)
            + (coverage * 0.35)
            + (term_density * 0.10)
            + (0.10 if exact_phrase else 0)
        )
        ranked.append((score, candidate))

    ranked.sort(key=lambda item: item[0], reverse=True)
    results = []
    seen = set()
    for _, candidate in ranked:
        normalized = _normalized_text(candidate['text'])
        if normalized in seen:
            continue
        seen.add(normalized)
        results.append(candidate)
        if len(results) == max_sources:
            break
    return results


def search_student_notes(student, question_text, question_words):
    """Return the best document chunks visible to the student."""
    notes = student_scope_filter(
        TeacherNote.query,
        TeacherNote,
        student,
    ).order_by(TeacherNote.created_at.desc()).all()
    note_entries = [
        {'title': note.title, 'content': note.content}
        for note in notes
    ]
    return rank_note_passages(
        question_text,
        question_words,
        note_entries,
        max_sources=30,
    )


def _question_intent(question_text):
    normalized = question_text.casefold()
    if re.search(r'\b(what is|what are|define|meaning of|definition of)\b', normalized):
        return 'definition'
    if re.search(r'\b(how does|how do|steps|process|procedure|work)\b', normalized):
        return 'process'
    if re.search(r'\b(difference|compare|versus| vs )\b', normalized):
        return 'comparison'
    if re.search(r'\b(four|five|six|seven|eight|list|approaches|types|steps)\b', normalized):
        return 'list'
    if re.search(r'\b(why|reason)\b', normalized):
        return 'why'
    return 'explanation'


def _truncate_to_words(text, max_words):
    words = text.split()
    if len(words) <= max_words:
        return text
    return ' '.join(words[:max_words])


def _select_answer_sources(question_text, sources):
    """Keep the most relevant sections for a complete explanation."""
    normalized_question = _normalized_text(question_text)
    if re.search(r'\btcp\b', normalized_question) and re.search(
        r'\bcongestion\b',
        normalized_question,
    ):
        preferred_headings = (
            'tcp congestion control',
            'congestion window',
            'congestion detection',
            'congestion policies',
            'slow start',
            'congestion avoidance',
            'fast recovery',
        )
        selected = []
        seen = set()
        for source in sources:
            source_text = _normalized_text(source['text'])
            if not any(
                source_text.startswith(heading)
                for heading in preferred_headings
            ):
                continue
            normalized = _normalized_text(source['text'])
            if normalized in seen:
                continue
            seen.add(normalized)
            selected.append(source)
        if selected:
            return selected
    return sources[:3]


def _extract_numbered_items(text):
    """Extract numbered list items from PDF text without breaking their descriptions."""
    items = []
    for match in NUMBERED_ITEM_PATTERN.finditer(text):
        item_text = re.sub(r'\s+', ' ', match.group(2)).strip()
        item_text = re.sub(r'^(\d+\.)\s+', '', item_text)
        item_text = re.sub(r'\s+\d+(?:\.)?$', '', item_text)
        item_text = item_text.rstrip(' .')
        if item_text:
            items.append(f'{match.group(1)}. {item_text}')
    return items


def build_document_answer(question_text, sources, question_words):
    """Build a direct answer from the best document sentences."""
    intent = _question_intent(question_text)
    if intent == 'list':
        list_items = []
        seen_items = set()
        for source in sources:
            for item in _extract_numbered_items(source['text']):
                normalized = _normalized_text(item)
                if normalized in seen_items:
                    continue
                seen_items.add(normalized)
                list_items.append(item)
        if list_items:
            return _truncate_to_words('\n'.join(list_items), MAX_ANSWER_WORDS)

    query_terms = _stem_terms(question_words)
    answer_parts = []
    seen = set()

    for source in _select_answer_sources(question_text, sources):
        sentences = _split_sentences(source['text'])
        if not sentences:
            continue

        sentence_scores = []
        for sentence_index, sentence in enumerate(sentences):
            terms = set(WORD_PATTERN.findall(sentence.casefold()))
            matches = query_terms.intersection(_stem_terms(terms))
            coverage = len(matches) / len(query_terms)
            semantic = _semantic_similarity(
                _normalized_text(question_text),
                _normalized_text(sentence),
            )
            marker_bonus = 0
            if intent == 'definition' and re.search(
                r'\b(is|are|means|refers to|defined as)\b',
                sentence,
                re.IGNORECASE,
            ):
                marker_bonus = 0.35
            elif intent == 'process' and re.search(
                r'\b(first|then|next|finally|steps|process|procedure|works)\b',
                sentence,
                re.IGNORECASE,
            ):
                marker_bonus = 0.35
            elif intent == 'why' and re.search(
                r'\b(because|since|due to|reason|causes|results in)\b',
                sentence,
                re.IGNORECASE,
            ):
                marker_bonus = 0.35

            position_score = 1 - (sentence_index / max(len(sentences), 1))
            score = (
                (semantic * 0.40)
                + (coverage * 0.45)
                + marker_bonus
                + (position_score * 0.15)
            )
            sentence_scores.append({
                'score': score,
                'sentence_index': sentence_index,
                'text': sentence,
            })

        best = max(sentence_scores, key=lambda item: item['score'])
        best_index = best['sentence_index']
        start = max(0, best_index - 2)
        end = min(len(sentences), best_index + 5)

        for item in sentence_scores[start:end]:
            normalized = _normalized_text(item['text'])
            if normalized in seen:
                continue
            seen.add(normalized)
            answer_parts.append(item['text'])

    answer = ' '.join(answer_parts)
    return _truncate_to_words(answer, MAX_ANSWER_WORDS)


def build_chat_response(student, question_text):
    """Generate a document-grounded answer or a small-talk reply."""
    normalized_question = re.sub(r'\s+', ' ', question_text.casefold()).strip()
    conversational_answer = match_conversational_reply(normalized_question)
    if conversational_answer is not None:
        return {'answer': conversational_answer}

    question_words = {
        word for word in re.findall(r'[a-z0-9]+', normalized_question)
        if len(word) > 1 and word not in STOP_WORDS
    }
    if not question_words:
        return {
            'answer': 'I’m not quite sure what you mean yet. Please rephrase your question.'
        }

    results = search_student_notes(
        student,
        question_text,
        question_words,
    )
    if not results:
        return {
            'answer': 'I could not find enough supporting information in the uploaded document.'
        }

    document_answer = build_document_answer(
        question_text,
        results,
        question_words,
    )
    if not document_answer:
        return {
            'answer': 'I could not find enough supporting information in the uploaded document.'
        }

    available_quizzes = student_scope_filter(
        Quiz.query.filter_by(is_published=True),
        Quiz,
        student,
    ).all()
    matching_quizzes = []
    for quiz in available_quizzes:
        topic_terms = set(re.findall(r'[a-z0-9]+', quiz.topic.casefold()))
        overlap = len(question_words.intersection(topic_terms))
        if overlap:
            matching_quizzes.append((overlap, quiz))
    matching_quizzes.sort(key=lambda item: item[0], reverse=True)

    practice = None
    practice_question_id = None
    feedback_subject, feedback_topic = classifier.classify_text(question_text)
    if matching_quizzes:
        practice_quiz = matching_quizzes[0][1]
        if practice_quiz.questions:
            question = practice_quiz.questions[0]
            practice_question_id = question.id
            feedback_subject = practice_quiz.subject
            feedback_topic = practice_quiz.topic
            practice = {
                'text': question.text,
                'options': {
                    'A': question.option_a,
                    'B': question.option_b,
                    'C': question.option_c,
                    'D': question.option_d,
                },
            }

    feedback = LearningFeedback(
        student_id=student.id,
        topic=feedback_topic,
        subject=feedback_subject,
        question_id=practice_question_id,
    )
    db.session.add(feedback)
    db.session.commit()

    return {
        'answer': document_answer,
        'sources': results,
        'feedback_id': feedback.id,
        'practice': practice,
    }
