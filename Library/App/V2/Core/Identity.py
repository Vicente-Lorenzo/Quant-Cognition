"""The component ids every app shell owns: `GlobalAPI`, whose placeholders `AppAPI` replaces with registered ids."""
from Library.App.V2.Core.Callback import ComponentID

class GlobalAPI:
    """
    The ids of the shell's components, storages and modals, shared by the app and by the callbacks that name them.

    Each attribute is a `ComponentID` placeholder, so decorators can name it at class-body time; `AppAPI.__init_ids__`
    shadows it on the instance with the registered id.
    """

    GLOBAL_LOCATION_ID: ComponentID | dict = ComponentID()
    GLOBAL_ROUTING_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_BRAND_ID: ComponentID | dict = ComponentID()
    GLOBAL_NAVIGATION_ID: ComponentID | dict = ComponentID()
    GLOBAL_NAVIGATION_TOGGLE_ID: ComponentID | dict = ComponentID()
    GLOBAL_CONTENT_ID: ComponentID | dict = ComponentID()
    GLOBAL_CONTENT_LOADING_ID: ComponentID | dict = ComponentID()
    GLOBAL_SIDEBAR_ID: ComponentID | dict = ComponentID()
    GLOBAL_SIDEBAR_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_SIDEBAR_LOADING_ID: ComponentID | dict = ComponentID()
    GLOBAL_SIDEBAR_COLLAPSE_ID: ComponentID | dict = ComponentID()

    GLOBAL_CONTACTS_ARROW_ID: ComponentID | dict = ComponentID()
    GLOBAL_CONTACTS_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_CONTACTS_COLLAPSE_ID: ComponentID | dict = ComponentID()
    GLOBAL_CONTACTS_ID: ComponentID | dict = ComponentID()

    GLOBAL_IMPORT_ID: ComponentID | dict = ComponentID()
    GLOBAL_IMPORT_UPLOAD_ID: ComponentID | dict = ComponentID()
    GLOBAL_EXPORT_ID: ComponentID | dict = ComponentID()
    GLOBAL_EXPORT_DOWNLOAD_ID: ComponentID | dict = ComponentID()

    GLOBAL_ENTER_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_REENTER_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_ROUTE_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_LEAVE_ASYNC_ID: ComponentID | dict = ComponentID()

    GLOBAL_MEMORY_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_SESSION_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOCAL_STORAGE_ID: ComponentID | dict = ComponentID()

    GLOBAL_CLEAN_MEMORY_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_MEMORY_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_SESSION_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_SESSION_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_LOCAL_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_LOCAL_ASYNC_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_RESET_BUTTON_ID: ComponentID | dict = ComponentID()
    GLOBAL_CLEAN_RESET_ASYNC_ID: ComponentID | dict = ComponentID()

    GLOBAL_MODAL_ID: ComponentID | dict = ComponentID()
    GLOBAL_MODAL_HEADER_ID: ComponentID | dict = ComponentID()
    GLOBAL_MODAL_BODY_ID: ComponentID | dict = ComponentID()
    GLOBAL_MODAL_FOOTER_ID: ComponentID | dict = ComponentID()
    GLOBAL_MODAL_BUTTON_ID: ComponentID | dict = ComponentID()

    GLOBAL_EMAIL_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_NOTIFICATION_ID: ComponentID | dict = ComponentID()
    GLOBAL_MOTTO_ID: ComponentID | dict = ComponentID()
    GLOBAL_MOTTO_ASYNC_ID: ComponentID | dict = ComponentID()

    GLOBAL_THEME_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_THEME_TOGGLE_ID: ComponentID | dict = ComponentID()
    GLOBAL_THEME_ICON_ID: ComponentID | dict = ComponentID()
    GLOBAL_ZONE_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_ZONE_ACTIVE_ID: ComponentID | dict = ComponentID()
    GLOBAL_USER_STORAGE_ID: ComponentID | dict = ComponentID()
    GLOBAL_MENU_ID: ComponentID | dict = ComponentID()
    GLOBAL_ACCOUNT_ICON_ID: ComponentID | dict = ComponentID()
    GLOBAL_MENU_USER_ID: ComponentID | dict = ComponentID()
    GLOBAL_MENU_SESSION_ID: ComponentID | dict = ComponentID()
    GLOBAL_MENU_SETTINGS_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGIN_OPEN_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGIN_ICON_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGIN_LABEL_ID: ComponentID | dict = ComponentID()

    GLOBAL_SETTINGS_THEME_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_THEME_ICON_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_THEME_LABEL_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_ZONE_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_AUTH_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_AUTH_ICON_ID: ComponentID | dict = ComponentID()
    GLOBAL_SETTINGS_AUTH_LABEL_ID: ComponentID | dict = ComponentID()

    GLOBAL_LOGINPAGE_USER_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGINPAGE_PASS_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGINPAGE_SUBMIT_ID: ComponentID | dict = ComponentID()
    GLOBAL_LOGINPAGE_SIGNUP_ID: ComponentID | dict = ComponentID()