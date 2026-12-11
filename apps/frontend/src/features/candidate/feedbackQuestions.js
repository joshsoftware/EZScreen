// The 1-5 ratings on the candidate feedback form, in the order shown.
// Keys match the core-api fields. `question` is what the candidate reads;
// `label` is the short name on the HR feedback card.
export const FEEDBACK_RATINGS = [
  {
    key: 'communication_rating',
    question: 'How clearly did the AI interviewer communicate with you?',
    label: "AI interviewer's communication",
  },
  {
    key: 'question_clarity_rating',
    question: 'How clear and relevant were the interview questions?',
    label: 'Clarity and relevance of questions',
  },
  {
    key: 'audio_timing_rating',
    question: 'How would you rate the audio quality and response timing?',
    label: 'Audio quality and response timing',
  },
  {
    key: 'overall_rating',
    question: 'How would you rate your overall interview experience?',
    label: 'Overall interview experience',
    required: true,
  },
]

export const OVERALL_RATING_KEY = 'overall_rating'

export const RATING_WORDS = ['Very poor', 'Poor', 'Okay', 'Good', 'Excellent']
