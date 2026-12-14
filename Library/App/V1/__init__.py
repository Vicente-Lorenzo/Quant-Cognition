"""The V1 web app framework on Dash: `AppAPI`, the app shell, its pages, components, callbacks, hosting and sign-in.

An app subclasses `AppAPI` and links `PageAPI` pages (or `FormAPI` and `LoginAPI`, which extend it) in `pages()`. The
import order matters: each module below may import only from those above it.
"""
from typing import TypeVar
# Declared before the imports because the page modules import it from this package while it is still loading
AppType = TypeVar("AppType", bound="AppAPI")
from Library.App.V1 import Session
from Library.App.V1.Session import *
from Library.App.V1.Component import (
    Component,
    parse_id,
    parse_classname,
    parse_style,
    ComponentAPI,
    IconAPI,
    TextAPI,
    LabelAPI,
    MarkdownAPI,
    IntervalAPI,
    StorageAPI,
    DownloadAPI,
    UploadAPI,
    Tone,
    ButtonAPI,
    ImageAPI,
    IframeAPI,
    ContainerAPI,
    RowContainerAPI,
    ColContainerAPI,
    ButtonContainerAPI,
    PaginatorAPI,
    DropdownAPI,
    DropdownContainerAPI,
    NavigatorAPI,
    NavigatorContainerAPI,
    TooltipAPI,
    LoadingAPI,
    NotificationAPI,
    ModalAPI
)
from Library.App.V1.Chart import (
    PlotlyAPI,
    MatplotlibAPI,
    BokehAPI,
    AltairAPI,
    PanelAPI,
    HoloviewsAPI,
    ChartAPI
)
from Library.App.V1.Layout import (
    LayoutAPI,
    DefaultLayoutAPI
)
from Library.App.V1.Callback import (
    ComponentID,
    Trigger,
    Output,
    Input,
    State,
    flatten,
    InjectionType,
    inject_callback_args,
    inject_clientside_callback,
    inject_serverside_callback,
    callback,
    clientside_callback,
    serverside_callback
)
from Library.App.V1.Injection import (
    InjectionAPI,
    OnClickInjectionAPI,
    OnCleanInjectionAPI,
    OnCleanMemoryInjectionAPI,
    OnCleanSessionInjectionAPI,
    OnCleanLocalInjectionAPI,
    OnCleanResetInjectionAPI,
    OnEnterInjectionAPI,
    OnReenterInjectionAPI,
    OnRouteInjectionAPI,
    OnLeaveInjectionAPI,
    LoadingInjectionAPI,
    LoadingContentInjectionAPI,
    LoadingSidebarInjectionAPI,
    InjectorAPI
)
from Library.App.V1.Hosting import HostingAPI, HubAPI
from Library.App.V1.Notification import NotifierAPI
from Library.App.V1.Page import PageAPI
from Library.App.V1.Form import FormAPI
from Library.App.V1.Login import LoginAPI
from Library.App.V1.App import AppAPI

__all__ = [
    "AppType",
    *Session.__all__,
    "Component",
    "parse_id",
    "parse_classname",
    "parse_style",
    "ComponentAPI",
    "ContainerAPI",
    "IconAPI",
    "TextAPI",
    "LabelAPI",
    "MarkdownAPI",
    "IntervalAPI",
    "StorageAPI",
    "DownloadAPI",
    "UploadAPI",
    "Tone",
    "ButtonAPI",
    "ImageAPI",
    "IframeAPI",
    "RowContainerAPI",
    "ColContainerAPI",
    "ButtonContainerAPI",
    "PaginatorAPI",
    "DropdownAPI",
    "DropdownContainerAPI",
    "NavigatorAPI",
    "NavigatorContainerAPI",
    "TooltipAPI",
    "LoadingAPI",
    "NotificationAPI",
    "PlotlyAPI",
    "MatplotlibAPI",
    "BokehAPI",
    "AltairAPI",
    "PanelAPI",
    "HoloviewsAPI",
    "ChartAPI",
    "ModalAPI",
    "LayoutAPI",
    "DefaultLayoutAPI",
    "ComponentID",
    "HostingAPI",
    "HubAPI",
    "NotifierAPI",
    "PageAPI",
    "FormAPI",
    "LoginAPI",
    "Trigger",
    "Output",
    "Input",
    "State",
    "flatten",
    "InjectionType",
    "inject_callback_args",
    "inject_clientside_callback",
    "inject_serverside_callback",
    "callback",
    "clientside_callback",
    "serverside_callback",
    "InjectionAPI",
    "OnClickInjectionAPI",
    "OnCleanInjectionAPI",
    "OnCleanMemoryInjectionAPI",
    "OnCleanSessionInjectionAPI",
    "OnCleanLocalInjectionAPI",
    "OnCleanResetInjectionAPI",
    "OnEnterInjectionAPI",
    "OnReenterInjectionAPI",
    "OnRouteInjectionAPI",
    "OnLeaveInjectionAPI",
    "LoadingInjectionAPI",
    "LoadingContentInjectionAPI",
    "LoadingSidebarInjectionAPI",
    "InjectorAPI",
    "AppAPI"
]