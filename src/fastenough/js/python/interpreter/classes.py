"""Classes and ``super`` (``sec-class-definitions``)."""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.environments import (
    Binding,
    DeclarativeEnvironment,
)
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import set_function_name
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.private import (
    PrivateElement,
    PrivateEnvironment,
    PrivateName,
    private_add,
)

from .core import EVAL, capture_frames, evaluate
from .expressions import (
    NAMED,
    evaluate_arguments,
    evaluate_named,
    property_name,
)
from .functions import (
    ESConstructor,
    ESFunction,
    declare_lexical,
    define_method_function,
    initialize_instance_elements,
    instantiate_function,
    make_constructor,
    make_method,
)
from .references import key_text, this_environment
from .static import ScopeInfo, function_info

__all__ = ["class_declaration", "class_definition", "super_call"]


class _ElementFunction(ESFunction):
    """The function the specification makes of a field initializer or of a
    static block: a method with no parameters, whose node is the element.
    """

    __slots__ = ("field_name",)

    def __init__(self, node: Any, cx: Any, home_object: JSObject, name: Any) -> None:
        super().__init__(
            cx.realm.intrinsics["%Function.prototype%"],
            None,
            cx,
            cx.lexical_environment,
            cx.private_environment,
        )
        self.node = node
        self.home_object = home_object
        #: What an anonymous function or class the field holds is named.
        self.field_name = name

    def call(self, this: Any, args: list[Any]) -> Any:
        agent = self.realm.agent
        cx = agent.push_context(self, self.realm)
        try:
            env = self._prepare(cx, Undefined)
            self._bind_this(env, this)
            node = self.node
            if type(node) is nodes.PropertyDefinition:
                value = evaluate_named(node.value, self.field_name, cx)
                if type(value) is GeneratorType:
                    value = yield value
                return value
            yield _static_block(node, cx, env)
            return Undefined
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()


def _static_block(node: Any, cx: Any, env: Any) -> Any:
    """``FunctionDeclarationInstantiation`` of a static block, which is
    strict and has no parameters, then its statements.
    """
    scope = node.info
    if scope is None:
        scope = node.info = ScopeInfo(node.body, True)
    for name in scope.var_names:
        env.bindings[name] = Binding(Undefined)
    for declaration in scope.lexical:
        declare_lexical(env, declaration)
    for declaration in scope.functions:
        env.bindings[declaration.id.name] = Binding(
            instantiate_function(declaration, cx, env)
        )
    for statement in node.body:
        result = EVAL[type(statement)](statement, cx)
        if type(result) is GeneratorType:
            yield result


class _Field:
    """A ClassFieldDefinition Record."""

    __slots__ = ("initializer", "key")

    def __init__(self, key: Any, initializer: _ElementFunction | None) -> None:
        self.key = key
        self.initializer = initializer

    def define_on(self, receiver: JSObject) -> Any:
        """``DefineField`` (``sec-definefield``)."""
        value: Any = Undefined
        if self.initializer is not None:
            value = yield self.initializer.call(receiver, [])
        if type(self.key) is PrivateName:
            private_add(receiver, PrivateElement(self.key, "field", value))
        else:
            yield operations.create_data_property_or_throw(receiver, self.key, value)


class _StaticBlockElement:
    __slots__ = ("function",)

    def __init__(self, function: _ElementFunction) -> None:
        self.function = function

    def define_on(self, receiver: JSObject) -> Any:
        yield self.function.call(receiver, [])


def _private_names(body: list[Any], outer: Any) -> PrivateEnvironment:
    env = PrivateEnvironment(outer)
    for element in body:
        if type(element) is not nodes.StaticBlock and (
            type(element.key) is nodes.PrivateIdentifier
        ):
            name = element.key.name
            if name not in env.names:
                env.names[name] = PrivateName("#" + name)
    return env


def class_definition(node: Any, cx: Any, binding: str | None, name: Any) -> Any:
    """``ClassDefinitionEvaluation``
    (``sec-runtime-semantics-classdefinitionevaluation``); ``binding`` is the
    class's own name in its scope, ``name`` its ``name`` property.
    """
    outer_env = cx.lexical_environment
    outer_private = cx.private_environment
    outer_strict = cx.strict
    class_env = DeclarativeEnvironment(outer_env)
    if binding is not None:
        class_env.create_immutable_binding(binding, True)
    body = node.body.body
    private_env = _private_names(body, outer_private)
    cx.strict = True  # all of a class is strict code
    try:
        intrinsics = cx.realm.intrinsics
        proto_parent = intrinsics["%Object.prototype%"]
        constructor_parent = intrinsics["%Function.prototype%"]
        if node.superClass is not None:
            cx.lexical_environment = class_env
            superclass = evaluate(node.superClass, cx)
            if type(superclass) is GeneratorType:
                superclass = yield superclass
            cx.node = node.superClass
            if superclass is Null:
                proto_parent = Null
            elif not (
                isinstance(superclass, JSObject) and superclass.construct is not None
            ):
                raise throw_type_error(
                    f"Class extends value {_show(superclass)} is not a "
                    "constructor or null"
                )
            else:
                proto_parent = yield operations.get(superclass, "prototype")
                if not (proto_parent is Null or isinstance(proto_parent, JSObject)):
                    raise throw_type_error(
                        "Class extends value does not have valid prototype "
                        f"property {_show(proto_parent)}"
                    )
                constructor_parent = superclass
        proto = JSObject(proto_parent)
        cx.lexical_environment = class_env
        cx.private_environment = private_env

        constructor_node = None
        for element in body:
            if type(element) is nodes.MethodDefinition and (
                element.kind == "constructor"
            ):
                constructor_node = element
        if constructor_node is None:
            function = ESConstructor(
                constructor_parent, None, cx, class_env, private_env
            )
            function.properties["length"] = PropertyDescriptor(0.0, False, False, True)
        else:
            value = constructor_node.value
            function = ESConstructor(
                constructor_parent, value, cx, class_env, private_env
            )
            function.properties["length"] = PropertyDescriptor(
                float(function_info(value).length), False, False, True
            )
        set_function_name(function, name)
        make_method(function, proto)
        make_constructor(function, False, proto)
        function.is_class_constructor = True
        function.source_start, function.source_end = node.start, node.end
        if node.superClass is not None:
            function.constructor_kind = "derived"
        proto.define_hidden("constructor", function)

        fields: list[Any] = []
        static_elements: list[Any] = []
        private_methods: dict[PrivateName, PrivateElement] = {}
        static_methods: dict[PrivateName, PrivateElement] = {}
        for element in body:
            if element is constructor_node:
                continue
            if type(element) is nodes.StaticBlock:
                block = _ElementFunction(element, cx, function, "")
                static_elements.append(_StaticBlockElement(block))
                continue
            home = function if element.static else proto
            key_node = element.key
            if type(key_node) is nodes.PrivateIdentifier:
                key = private_env.names[key_node.name]
            else:
                key = property_name(element, cx)
                if type(key) is GeneratorType:
                    key = yield key
            if type(element) is nodes.PropertyDefinition:
                initializer = None
                if element.value is not None:
                    field_name = key.description if type(key) is PrivateName else key
                    initializer = _ElementFunction(element, cx, home, field_name)
                record = _Field(key, initializer)
                (static_elements if element.static else fields).append(record)
                continue
            kind = element.kind
            prefix = None if kind == "method" else kind
            if type(key) is PrivateName:
                method = define_method_function(
                    element.value, cx, home, key.description, prefix
                )
                methods = static_methods if element.static else private_methods
                if kind == "method":
                    methods[key] = PrivateElement(key, "method", method)
                else:
                    accessor = methods.get(key)
                    if accessor is None:
                        accessor = methods[key] = PrivateElement(key, "accessor")
                    setattr(accessor, kind, method)
                continue
            method = define_method_function(element.value, cx, home, key, prefix)
            if kind == "method":
                desc = PropertyDescriptor(method, True, False, True)
            else:
                desc = PropertyDescriptor(enumerable=False, configurable=True)
                setattr(desc, kind, method)
            yield operations.define_property_or_throw(home, key, desc)

        cx.lexical_environment = outer_env
        if binding is not None:
            class_env.initialize_binding(binding, function)
        function.private_methods = tuple(private_methods.values())
        function.class_fields = tuple(fields)
        for element in static_methods.values():
            private_add(function, element)
        for element in static_elements:
            yield element.define_on(function)
        return function
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer_env
        cx.private_environment = outer_private
        cx.strict = outer_strict


def _show(value: Any) -> str:
    if value is Undefined:
        return "undefined"
    if value is Null:
        return "null"
    if isinstance(value, JSObject) and value.call is not None:
        return "[function]"
    return key_text(value)


def class_declaration(node: Any, cx: Any) -> Any:
    """``BindingClassDeclarationEvaluation``."""
    name = node.id.name
    value = yield class_definition(node, cx, name, name)
    env = cx.lexical_environment
    while name not in env.bindings:
        env = env.outer
    pending = env.initialize_binding(name, value)
    if pending is not None:
        yield pending
    return None


def _named_class(node: Any, name: Any, cx: Any) -> Any:
    return class_definition(node, cx, None, name)


def _class_expression(node: Any, cx: Any) -> Any:
    if node.id is None:
        return class_definition(node, cx, None, "")
    name = node.id.name
    return class_definition(node, cx, name, name)


def super_call(node: Any, cx: Any) -> Any:
    """``sec-super-keyword-runtime-semantics-evaluation``, ``SuperCall``."""
    env = this_environment(cx)
    new_target = env.new_target
    function = env.function
    parent = yield function.get_prototype_of()
    args = yield evaluate_arguments(node.arguments, cx)
    cx.node = node
    if not (isinstance(parent, JSObject) and parent.construct is not None):
        class_name = function.properties.get("name")
        of = class_name.value if class_name and class_name.value else "anonymous class"
        raise throw_type_error(
            f"Super constructor {_show(parent)} of {of} is not a constructor"
        )
    result = yield parent.construct(args, new_target)
    env.bind_this_value(result)
    yield initialize_instance_elements(result, function)
    return result


NAMED[nodes.ClassExpression] = _named_class
EVAL[nodes.ClassExpression] = _class_expression
