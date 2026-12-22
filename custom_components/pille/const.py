"""Constants for PILLE."""

from typing import Final

DOMAIN: Final = "pille"

SUBENTRY_PERSON: Final = "person"
SUBENTRY_MEDICATION: Final = "medication"
SUBENTRY_PLAN: Final = "plan"
SUBENTRY_DOCTOR: Final = "doctor"

# Person
CONF_NAME: Final = "name"
CONF_HA_USER: Final = "ha_user"
CONF_NOTIFY: Final = "notify"
CONF_ALARM_SENSOR: Final = "alarm_sensor"
CONF_SHOW_ON_LOCK_SCREEN: Final = "show_on_lock_screen"

# Medication
CONF_DISPLAY_NAME: Final = "display_name"
CONF_STRENGTH: Final = "strength"
CONF_UNIT: Final = "unit"
CONF_PACKAGE_SIZE: Final = "package_size"
CONF_PRESCRIPTION: Final = "prescription"
CONF_MIN_STOCK: Final = "min_stock"
CONF_INITIAL_STOCK: Final = "initial_stock"

# Reordering a medication
CONF_DOCTOR: Final = "doctor"
CONF_BUFFER_DAYS: Final = "buffer_days"
CONF_PACKAGES: Final = "packages"
CONF_AUTOMATIC: Final = "automatic"

DEFAULT_BUFFER_DAYS: Final = 7

# Doctor
CONF_METHOD: Final = "method"
CONF_EMAIL: Final = "email"
CONF_PHONE: Final = "phone"
CONF_FORM_URL: Final = "form_url"
CONF_ADDRESS: Final = "address"
CONF_HOURS: Final = "hours"
CONF_LEAD_DAYS: Final = "lead_days"
CONF_VACATION_FROM: Final = "vacation_from"
CONF_VACATION_TO: Final = "vacation_to"
CONF_SUBJECT: Final = "subject"
CONF_TEMPLATE: Final = "template"

DEFAULT_LEAD_DAYS: Final = 5

# Plan
CONF_PERSON: Final = "person"
CONF_MEDICATION: Final = "medication"
CONF_DOSE: Final = "dose"
CONF_RHYTHM: Final = "rhythm"
CONF_WEEKDAYS: Final = "weekdays"
CONF_INTERVAL_DAYS: Final = "interval_days"
CONF_START_DATE: Final = "start_date"
CONF_END_DATE: Final = "end_date"
CONF_TIMING: Final = "timing"
CONF_TIMES: Final = "times"
CONF_ALARM_MINUTES: Final = "alarm_minutes"
CONF_ALARM_FROM: Final = "alarm_from"
CONF_ALARM_TO: Final = "alarm_to"
CONF_ALARM_LATEST: Final = "alarm_latest"
CONF_ESCALATION: Final = "escalation"
CONF_LOUD: Final = "loud"

# Options
OPT_SNOOZE_MINUTES: Final = "snooze_minutes"
OPT_REPEAT_MINUTES: Final = "repeat_minutes"
OPT_MISSED_AFTER_HOURS: Final = "missed_after_hours"
OPT_ALARM_CHAIN_MINUTES: Final = "alarm_chain_minutes"
OPT_MAIL_SERVICE: Final = "mail_service"
OPT_MAIL_DRAFT: Final = "mail_draft"

DEFAULT_OPTIONS: Final[dict[str, int]] = {
    OPT_SNOOZE_MINUTES: 15,
    OPT_REPEAT_MINUTES: 10,
    OPT_MISSED_AFTER_HOURS: 4,
    OPT_ALARM_CHAIN_MINUTES: 15,
}

EVENT_NOTIFICATION_ACTION: Final = "mobile_app_notification_action"
ACTION_PREFIX: Final = "PILLE"

WEEKDAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
