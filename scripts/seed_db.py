from app import app
from models import Doubt, db

SAMPLE_DOUBTS = [
    ("How do I convert a table from 2NF to 3NF?", "DBMS", "Normalization"),
    ("What is transitive dependency in normalization?", "DBMS", "Normalization"),
    ("Difference between 1NF, 2NF, and 3NF?", "DBMS", "Normalization"),
    ("Explain conflict serializability with schedule examples", "DBMS", "Transactions"),
    ("What are ACID properties in database transactions?", "DBMS", "Transactions"),
    ("How does B+ tree indexing speed up SQL queries?", "DBMS", "Indexing"),
    ("How does LRU page replacement algorithm work with 3 frames?", "OS", "Page Replacement"),
    ("Difference between FIFO and LRU page replacement?", "OS", "Page Replacement"),
    ("What is page fault and thrashing in virtual memory?", "OS", "Page Replacement"),
    ("Explain Round Robin CPU scheduling algorithm with time quantum", "OS", "Process Scheduling"),
    ("What is a deadlock and how to prevent it using Banker's algorithm?", "OS", "Deadlocks"),
    ("Explain 3-way handshake process in TCP connection", "Computer Networks", "Transport Layer"),
    ("Difference between TCP and UDP protocols?", "Computer Networks", "Transport Layer"),
    ("How does subnetting work in IPv4 addressing?", "Computer Networks", "IP Addressing"),
]


def main():
    with app.app_context():
        db.create_all()
        if Doubt.query.count() == 0:
            for raw_text, subject, topic in SAMPLE_DOUBTS:
                db.session.add(
                    Doubt(raw_text=raw_text, predicted_subject=subject, predicted_topic=topic)
                )
            db.session.commit()
            print("Database populated with initial seed doubts successfully!")
        else:
            print("Database already contains data. Skipping seed.")


if __name__ == '__main__':
    main()
