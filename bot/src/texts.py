"""Every fixed message the bot sends (design 7.2, 7.3, 7.10, 7.12). Plain code, no LLM."""

# --- Sign-up (7.3) ---
GREET = (
    "Hi! I'm the household ordering assistant. To join, an Admin needs to approve "
    "you.\n\nWhat's your name?"
)
GREET_TYPE_NAME = " Please type your first and last name."
GREET_WITH_PROFILE = ' Tap below to use "{name}", or type your first and last name.'
ASK_NAME = "What's your name? Please type your first and last name."
ASK_LAST_NAME = "Thanks, {fname}. What's your last name?"
NAME_INVALID = (
    "Sorry, I couldn't read that as a name. Please type your first and last name, "
    'for example "Priya Shah".'
)
CONFIRM_JOIN = (
    "Your messages and photos are processed by WhatsApp (Meta) and Google's AI. Google "
    "may use them to improve its AI, and people at Google may read them, so please "
    "don't send private details or photos of people or documents.\n\n"
    "Members must be 18 or older.\n\nAsk to join as *{name}*?"
)
JOIN_SENT = "Thanks! I've asked the Admins. I'll message you when you're in."
JOIN_ALREADY = "You've already asked to join. I'll message you once an Admin decides."
TYPE_PLEASE = "Please type your answer as a text message."

BTN_USE_PROFILE = 'Use "{name}"'
BTN_USE_PROFILE_SHORT = "Use my WhatsApp name"
BTN_TYPE_NAME = "Type my name"
BTN_ASK_TO_JOIN = "Ask to join"
BTN_CHANGE_NAME = "Change name"

# --- Routing by account state (7.2) ---
PENDING = (
    "Your request to join is waiting for an Admin. I'll message you once it's approved."
)
DENIED = "Your request to join wasn't approved. Please talk to a household Admin."
DEACTIVATED = "Your account is deactivated. Please talk to a household Admin."

# --- Active members until the agent arrives (M10) ---
COMING_SOON = (
    "You're all set up. I can't take orders over WhatsApp just yet; that's coming "
    "soon. I'll still send you updates here."
)
VOICE_NOT_SUPPORTED = (
    "Sorry, I can't listen to voice messages. Please type your message."
)
UNSUPPORTED = "Sorry, I can only read text messages and photos."
SLOW_DOWN = "Slow down a little, please. I'll answer again in a few minutes."
APOLOGY = "Something went wrong on our side. Please try again."
NO_PERMISSION = "You don't have permission to do that."

# --- Join decisions by an Admin (7.8) ---
JOIN_REQUEST = (
    "{name} ({phone}) wants to join the household ordering chat.\n\n"
    "Approve only adults who live outside the EEA, the UK and Switzerland."
)
JOIN_REQUESTS_WAITING = "{n} people are waiting to join. The oldest are below."
JOIN_REQUESTS_WAITING_ONE = "Someone is waiting to join:"
BTN_APPROVE = "Approve"
BTN_DENY = "Deny"
APPROVED_DONE = "Done: {name} is approved. I've sent them a welcome message."
DENIED_DONE = "Done: {name}'s request was denied. I've let them know."
DECIDED_BY_YOU = "You already {verb} this request."
DECISION_GONE = "That join request no longer exists."

# --- Notifications (7.10); wording matches the M11 templates ---
WELCOME = 'Welcome, {fname}! You can now add things to the shared cart. Say "help" to see how.'

YES_WORDS = frozenset(
    {"yes", "y", "yeah", "yep", "ok", "okay", "confirm", "sure", "👍"}
)
