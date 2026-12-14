from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np

def find_similar_doubts(new_doubt, existing_doubts_list, threshold=0.45):
    """
    Compares a newly submitted doubt against past doubts.
    Returns similar past questions if similarity score exceeds threshold.
    """
    if not existing_doubts_list:
        return []

    all_texts = existing_doubts_list + [new_doubt]
    vectorizer = TfidfVectorizer(stop_words='english')
    tfidf_matrix = vectorizer.fit_transform(all_texts)

    # Calculate similarity between new doubt (last element) and all previous doubts
    similarities = cosine_similarity(tfidf_matrix[-1], tfidf_matrix[:-1])[0]

    similar_matches = []
    for idx, score in enumerate(similarities):
        if score >= threshold:
            similar_matches.append({
                'text': existing_doubts_list[idx],
                'similarity_score': round(float(score), 2)
            })

    # Sort matches by highest similarity score
    similar_matches.sort(key=lambda x: x['similarity_score'], reverse=True)
    return similar_matches