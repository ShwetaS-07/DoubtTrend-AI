from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


def find_similar_doubts(new_doubt, existing_doubts_list, threshold=0.45):
    """Compare a newly submitted doubt against past doubts using TF-IDF cosine similarity."""
    if not existing_doubts_list:
        return []

    all_texts = existing_doubts_list + [new_doubt]
    vectorizer = TfidfVectorizer(stop_words='english')
    tfidf_matrix = vectorizer.fit_transform(all_texts)

    similarities = cosine_similarity(tfidf_matrix[-1], tfidf_matrix[:-1])[0]

    similar_matches = []
    for idx, score in enumerate(similarities):
        if score >= threshold:
            similar_matches.append({
                'text': existing_doubts_list[idx],
                'similarity_score': round(float(score), 2),
            })

    similar_matches.sort(key=lambda item: item['similarity_score'], reverse=True)
    return similar_matches
