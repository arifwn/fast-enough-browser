"""HTML parsing and the DOM tree. Pure Python, standard library only."""

from fastenough.css.selectors import SelectorError

from . import forms
from ._agent import (
    set_activation_behavior_provider,
    set_exception_reporter,
)
from .abort import AbortController, AbortSignal
from .attributes import ClassList
from .errors import (
    AbortError,
    DOMException,
    IndexSizeError,
    InvalidStateError,
    NotSupportedError,
)
from .events import (
    ActivationBehavior,
    CustomEvent,
    Event,
    EventListener,
    EventTarget,
    MouseEvent,
    fire_event,
)
from .html.parser import Parser, parse, parse_bytes
from .html.scripting import Script, ScriptHost
from .html.treebuilder import parse_fragment
from .mutation import (
    MutationObserver,
    MutationRecord,
    set_mutation_microtask_hook,
)
from .namespaces import (
    HTML_NAMESPACE,
    MATHML_NAMESPACE,
    SVG_NAMESPACE,
    XLINK_NAMESPACE,
    XML_NAMESPACE,
    XMLNS_NAMESPACE,
)
from .nodes import (
    CharacterData,
    Comment,
    ControlElement,
    Document,
    DocumentFragment,
    DocumentType,
    Element,
    HierarchyRequestError,
    Node,
    ParentNode,
    TemplateElement,
    Text,
)
from .state import (
    focused_element,
    set_focused_element,
    set_target_element,
    target_element,
)

__all__ = [
    "HTML_NAMESPACE",
    "MATHML_NAMESPACE",
    "SVG_NAMESPACE",
    "XLINK_NAMESPACE",
    "XMLNS_NAMESPACE",
    "XML_NAMESPACE",
    "AbortController",
    "AbortError",
    "AbortSignal",
    "ActivationBehavior",
    "CharacterData",
    "ClassList",
    "Comment",
    "ControlElement",
    "CustomEvent",
    "DOMException",
    "Document",
    "DocumentFragment",
    "DocumentType",
    "Element",
    "Event",
    "EventListener",
    "EventTarget",
    "HierarchyRequestError",
    "IndexSizeError",
    "InvalidStateError",
    "MouseEvent",
    "MutationObserver",
    "MutationRecord",
    "Node",
    "NotSupportedError",
    "ParentNode",
    "Parser",
    "Script",
    "ScriptHost",
    "SelectorError",
    "TemplateElement",
    "Text",
    "fire_event",
    "focused_element",
    "forms",
    "parse",
    "parse_bytes",
    "parse_fragment",
    "set_activation_behavior_provider",
    "set_exception_reporter",
    "set_focused_element",
    "set_mutation_microtask_hook",
    "set_target_element",
    "target_element",
]
