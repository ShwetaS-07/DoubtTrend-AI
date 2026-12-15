from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.naive_bayes import MultinomialNB

# Seed data for initial classification training
TRAINING_DATA = [
    ("How to convert 2NF to 3NF?", "DBMS", "Normalization"),
    ("What is third normal form in database design?", "DBMS", "Normalization"),
    ("Explain functional dependency and candidate keys", "DBMS", "Normalization"),
    ("What is serializability in transaction processing?", "DBMS", "Transactions"),
    ("How does ACID property guarantee consistency?", "DBMS", "Transactions"),
    ("How does LRU page replacement algorithm work?", "OS", "Page Replacement"),
    ("What is page fault and thrashing in virtual memory?", "OS", "Page Replacement"),
    ("Explain CPU scheduling using Round Robin algorithm", "OS", "Process Scheduling"),
]


class DoubtClassifier:
    """Classify academic doubts into subject and topic using TF-IDF + Naive Bayes."""

    def __init__(self):
        texts = [item[0] for item in TRAINING_DATA]
        self.subjects = [item[1] for item in TRAINING_DATA]
        self.topics = [item[2] for item in TRAINING_DATA]

        self.vectorizer = TfidfVectorizer(stop_words='english')
        features = self.vectorizer.fit_transform(texts)

        self.clf_subject = MultinomialNB()
        self.clf_subject.fit(features, self.subjects)

        self.clf_topic = MultinomialNB()
        self.clf_topic.fit(features, self.topics)

    def classify_text(self, text):
        vec = self.vectorizer.transform([text])
        subject = self.clf_subject.predict(vec)[0]
        topic = self.clf_topic.predict(vec)[0]
        return subject, topic

    def calculate_similar_grouping(self, doubt_list):
        if not doubt_list:
            return []
        vecs = self.vectorizer.transform(doubt_list)
        return cosine_similarity(vecs)


classifier = DoubtClassifier()
AVAILABLE_SUBJECTS = sorted(set(classifier.subjects))
