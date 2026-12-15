"""A breadcrumb trail for the V2 app: `CrumbAPI`, one step, and `BreadcrumbAPI`, the navigation bar of the steps."""
from dash import dcc, html
from dataclasses import dataclass, field

from Library.App.V2.Component.Component import Component, ComponentAPI

@dataclass(kw_only=True)
class CrumbAPI:
    """One step of a trail: a label and, for a link, an address."""

    label: str
    href: str = None

    @classmethod
    def resolve(cls, entry) -> "CrumbAPI":
        """
        Normalizes an entry into a step.

        Args:
            entry: A step, a (label, href) pair, a (label,) tuple or a plain label.
        """
        if isinstance(entry, CrumbAPI): return entry
        if isinstance(entry, (tuple, list)): return cls(label=str(entry[0]), href=entry[1] if len(entry) > 1 else None)
        return cls(label=str(entry))

@dataclass(kw_only=True)
class BreadcrumbAPI(ComponentAPI):
    """A trail of steps separated by a marker; every step but the last is a link when it has an address."""

    classname: str = "breadcrumb-trail"
    builder: type[Component] = html.Nav

    trail: list = field(default_factory=list)
    separator: str = "›"

    def crumbs(self) -> list:
        """Returns the steps of the trail, skipping None entries."""
        return [CrumbAPI.resolve(entry) for entry in self.trail if entry is not None]

    def build(self) -> list[Component]:
        """Builds the trail, with the last step marked as the current one."""
        crumbs = self.crumbs()
        elements = []
        for index, crumb in enumerate(crumbs):
            if index: elements.append(html.Span(self.separator, className="crumb-separator"))
            last = index == len(crumbs) - 1
            if crumb.href and not last: elements.append(dcc.Link(crumb.label, href=crumb.href, className="crumb"))
            else: elements.append(html.Span(crumb.label, className="crumb crumb-current" if last else "crumb"))
        return self.serialize([self.builder(elements, **self.arguments())])