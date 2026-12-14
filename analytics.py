import pandas as pd
from database import Doubt

def get_dashboard_metrics():
    doubts = Doubt.query.all()
    if not doubts:
        return {
            'total_doubts': 0,
            'subject_counts': {},
            'topic_counts': {},
            'top_difficult_topic': "N/A",
            'alerts': []
        }

    data = [{'subject': d.predicted_subject, 'topic': d.predicted_topic, 'date': d.created_at} for d in doubts]
    df = pd.DataFrame(data)

    subject_counts = df['subject'].value_counts().to_dict()
    topic_counts = df['topic'].value_counts().to_dict()
    
    # Identify topic with highest doubt count
    top_topic = df['topic'].mode()[0] if not df.empty else "N/A"
    
    # Generate automated alerts for high difficulty topics
    alerts = []
    for topic, count in topic_counts.items():
        if count >= 3:
            alerts.append({
                'topic': topic,
                'count': count,
                'message': f"High friction detected in '{topic}' ({count} reported doubts). Recommended action: Review session."
            })

    return {
        'total_doubts': len(df),
        'subject_counts': subject_counts,
        'topic_counts': topic_counts,
        'top_difficult_topic': top_topic,
        'alerts': alerts
    }