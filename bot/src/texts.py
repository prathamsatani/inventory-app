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
FORM_NAME_INVALID = (
    "Sorry, I couldn't read that as a name. Please fill in the form again, or type "
    'your first and last name, for example "Priya Shah".'
)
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

# --- Agent (7.4-7.12) ---
STUCK = "I got stuck — could you say that another way?"
LLM_DOWN = "I can't think right now — please try again in a few minutes."
QUOTA_OUT = (
    "I've used up my thinking for today. Please try again tomorrow, or ask an Admin "
    "to add it in the console."
)
BLOCKED = "Sorry, I can't help with that. Could you put it another way?"
PHOTO_FAILED = "Sorry, I couldn't open that photo. Could you send it again?"
START_OVER_WORDS = frozenset({"start over", "restart", "reset", "new chat"})
STARTED_OVER = "Okay, starting fresh. What do you need?"
CONFIRM_ASK = "{summary}\n\nShall I go ahead?"
CONFIRM_MANY = "I'll make these changes:\n{lines}\n\nShall I go ahead?"
NOT_ADDED = "Not added:\n{lines}"
BTN_CONFIRM = "Confirm"
BTN_CANCEL = "Cancel"
CANCELLED = "Okay, I didn't change anything."
EXPIRED = "That confirmation has expired, so nothing changed. Please ask again."
DONE = "Done. {lines}."
PARTLY_DONE = "Done: {done}.\nNot done: {failed}"
NOT_DONE = "That didn't work: {failed}"
CHOOSE_BUTTON = "Choose"
FORM_PROBLEM = "That form didn't go through: {problem} Here it is again."
CONSOLE_LINK = (
    "Here's your one-time link to set up the web console (valid for {minutes} "
    "minutes):\n{url}"
)
NO_NO_WORDS = frozenset({"no", "n", "nope", "cancel", "stop", "👎"})

# Backend errors in plain words (7.12); keys are the backend's error codes.
ERRORS = {
    "no_open_cart": "There's no open cart right now. An Admin needs to start one.",
    "no_own_cart": "You don't have an open cart. Open one first.",
    "cart_not_open": "{what} goes in {cart}, which isn't open right now.",
    "cart_changed": "That now goes to {title}, so nothing changed. Please check and try again.",
    "vendor_unowned": "No Admin looks after that shop yet, so it can't be added. A Superadmin has been told.",
    "vendor_inactive": "That shop is no longer used.",
    "not_cart_owner": "That cart is run by {owner}, so only they can do that.",
    "already_handled": "That request was already {action}{by}.",
    "wrong_owner": "That product's shop belongs to another Admin's cart. Move the request there instead.",
    "vendor_in_open_cart": "That shop still has items or requests in your open cart.",
    "owner_has_open_cart": "That person has an open cart. It needs to be checked out or cancelled first.",
    "no_vendors": "You don't look after any shops yet. Claim some in the console first.",
    "in_triage": "That request is on the triage list. Move it into your cart first (route_request).",
    "cart_closed": "The cart was just ordered, so nothing changed.",
    "requests_pending": "{n} item requests still need a decision before checkout.",
    "cart_empty": "The cart is empty, so there's nothing to order.",
    "open_cart_exists": "You already have an open cart.",
    "not_pending": "Someone already decided this request.",
    "item_gone": "I couldn't find that any more — someone may have removed it.",
    "not_yours": "That belongs to someone else, so only an Admin can change it.",
    "conflict": "Someone changed the cart at the same moment. Please try again.",
    "server": "Something went wrong on our side and nothing changed. Please try again.",
}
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
