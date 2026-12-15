"""Testing Library capability adapters (explicit registration only)."""

from app.testing_library.capabilities.api_testing import (
    API_TESTING_METADATA,
    ApiTestingCapability,
    register_api_testing_capability,
)
from app.testing_library.capabilities.auto_signup import (
    AUTO_SIGNUP_METADATA,
    AutoSignupCapability,
    register_auto_signup_capability,
)
from app.testing_library.capabilities.form_testing import (
    FORM_TESTING_METADATA,
    FormTestingCapability,
    register_form_testing_capability,
)
from app.testing_library.capabilities.login_testing import (
    LOGIN_TESTING_METADATA,
    LoginTestingCapability,
    register_login_testing_capability,
)
from app.testing_library.capabilities.security_testing import (
    SECURITY_TESTING_METADATA,
    SecurityFinding,
    SecurityTestingCapability,
    register_security_testing_capability,
)

__all__ = [
    "API_TESTING_METADATA",
    "AUTO_SIGNUP_METADATA",
    "FORM_TESTING_METADATA",
    "LOGIN_TESTING_METADATA",
    "SECURITY_TESTING_METADATA",
    "ApiTestingCapability",
    "AutoSignupCapability",
    "FormTestingCapability",
    "LoginTestingCapability",
    "SecurityFinding",
    "SecurityTestingCapability",
    "register_api_testing_capability",
    "register_auto_signup_capability",
    "register_form_testing_capability",
    "register_login_testing_capability",
    "register_security_testing_capability",
]
