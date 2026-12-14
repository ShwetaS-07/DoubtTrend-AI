from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.naive_bayes import MultinomialNB
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np

# Seed data for initial classification training
TRAINING_DATA = [
    ("How to convert 2NF to 3NF?", "DBMS", "Normalization"),
    ("What is third normal form in database design?", "DBMS", "Normalization"),
    ("Explain functional dependency and candidate keys", "DBMS", "Normalization"),
    ("What is serializability in transaction processing?", "DBMS", "Transactions"),
    ("How does ACID property guarantee consistency?", "DBMS", "Transactions"),
    ("How does LRU page replacement algorithm work?", "OS", "Page Replacement"),
    ("What is page fault and thrashing in virtual memory?", "OS", "Page Replacement"),
    ("Explain CPU scheduling using Round Robin algorithm", "OS", "Process Scheduling")
]

class DoubtClassifier:
    def __init__(self):
        texts = [item[0] for item in TRAINING_DATA]
        self.subjects = [item[1] for item in TRAINING_DATA]
        self.topics = [item[2] for item in TRAINING_DATA]
        
        self.vectorizer = TfidfVectorizer(stop_words='english')
        X = self.vectorizer.fit_transform(texts)
        
        self.clf_subject = MultinomialNB()
        self.clf_subject.fit(X, self.subjects)
        
        self.clf_topic = MultinomialNB()
        self.clf_topic.fit(X, self.topics)

    def classify_text(self, text):
        vec = self.vectorizer.transform([text])
        subject = self.clf_subject.predict(vec)[0]
        topic = self.clf_topic.predict(vec)[0]
        return subject, topic

    def calculate_similar_grouping(self, doubt_list):
        if not doubt_list:
            return []
        vecs = self.vectorizer.transform(doubt_list)
        sim_matrix = cosine_similarity(vecs)
        return sim_matrix