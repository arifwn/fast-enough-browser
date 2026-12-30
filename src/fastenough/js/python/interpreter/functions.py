"""ECMAScript function objects (``sec-ecmascript-function-objects``)."""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.arguments import (
    create_mapped_arguments_object,
    create_unmapped_arguments_object,
)
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.environments import (
    Binding,
    DeclarativeEnvironment,
    FunctionEnvironment,
)
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import (
    FunctionObject,
    set_function_length,
    set_function_name,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.promises import (
    new_intrinsic_promise_capability,
    reject_promise,
)

from .async_functions import async_block_start, async_function_body
from .async_generators import AsyncGeneratorObject
from .core import EVAL, RETURN, Abrupt, capture_frames, evaluate
from .generators import GeneratorObject, generator_body
from .static import block_declarations, function_info

__all__ = [
    "ESAsyncFunction",
    "ESAsyncGeneratorFunction",
    "ESConstructor",
    "ESFunction",
    "ESGeneratorFunction",
    "block_instantiation",
    "define_method_function",
    "instantiate_function",
    "is_anonymous_function_definition",
    "make_constructor",
    "make_method",
]


class ESFunction(FunctionObject):
    """An ECMAScript function object that is not a constructor."""

    __slots__ = (
        "class_fields",
        "constructor_kind",
        "environment",
        "home_object",
        "is_class_constructor",
        "node",
        "private_environment",
        "private_methods",
        "realm",
        "script",
        "source_end",
        "source_start",
        "strict",
        "this_mode",
    )

    def __init__(
        self,
        prototype: Any,
        node: Any,
        cx: Any,
        environment: Any,
        private_environment: Any,
    ) -> None:
        """``OrdinaryFunctionCreate``; ``node`` is ``None`` for the default
        constructor of a class.
        """
        super().__init__(prototype)
        self.node = node
        self.environment = environment
        self.private_environment = private_environment
        self.realm = cx.realm
        self.script = cx.script
        self.home_object: Any = None
        self.is_class_constructor = False
        self.constructor_kind = "base"
        self.class_fields: tuple[Any, ...] = ()
        self.private_methods: tuple[Any, ...] = ()
        if node is None:
            self.strict = True
            self.this_mode = "strict"
            self.source_start = self.source_end = 0
            return
        self.strict = node.strict
        if type(node) is nodes.ArrowFunctionExpression:
            self.this_mode = "lexical"
        else:
            self.this_mode = "strict" if node.strict else "global"
        self.source_start = node.source_start
        self.source_end = node.end

    #: Whether ``yield`` and ``return`` in the body await their values.
    async_generator = False

    def source_text(self) -> str:
        return self.script.source[self.source_start : self.source_end]

    # [[Call]]

    def call(self, this: Any, args: list[Any]) -> Any:
        """``sec-ecmascript-function-objects-call-thisargument-argumentslist``."""
        agent = self.realm.agent
        cx = agent.push_context(self, self.realm)
        try:
            if self.is_class_constructor:
                name = self.properties.get("name")
                raise throw_type_error(
                    "Class constructor "
                    f"{from_code_units(name.value) if name else ''} "
                    "cannot be invoked without 'new'"
                )
            # ``_prepare`` and, in strict code, ``_bind_this``.
            env = FunctionEnvironment(self, Undefined)
            cx.lexical_environment = cx.variable_environment = env
            cx.private_environment = self.private_environment
            cx.script = self.script
            cx.strict = self.strict
            if self.this_mode == "strict":
                env.this_value = this
                env.this_status = "initialized"
            else:
                self._bind_this(env, this)
            node = self.node
            info = node.info or function_info(node)
            if info.simple:
                _instantiate_simple(self, cx, env, info, args)
            else:
                yield _instantiate(self, cx, env, info, args)
            if type(node) is nodes.ArrowFunctionExpression and node.expression:
                result = evaluate(node.body, cx)
                if type(result) is GeneratorType:
                    result = yield result
                return result
            for statement in node.body.body:
                if type(statement) is nodes.ReturnStatement:
                    # ``return`` here needs no completion record, nor a
                    # generator to wrap a call in one.
                    argument = statement.argument
                    if argument is None:
                        return Undefined
                    result = evaluate(argument, cx)
                    if type(result) is GeneratorType:
                        result = yield result
                    return result
                result = EVAL[type(statement)](statement, cx)
                if type(result) is GeneratorType:
                    result = yield result
                if type(result) is Abrupt and result.kind is RETURN:
                    return result.value
            return Undefined
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()

    def _prepare(self, cx: Any, new_target: Any) -> FunctionEnvironment:
        """``PrepareForOrdinaryCall``."""
        env = FunctionEnvironment(self, new_target)
        cx.lexical_environment = cx.variable_environment = env
        cx.private_environment = self.private_environment
        cx.script = self.script
        cx.strict = self.strict
        return env

    def _bind_this(self, env: FunctionEnvironment, this: Any) -> None:
        """``OrdinaryCallBindThis``."""
        mode = self.this_mode
        if mode == "lexical":
            return
        if mode == "global":
            if this is Undefined or this is Null:
                this = self.realm.intrinsics["%GlobalEnv%"].global_this
            else:
                this = conversions.to_object(this, self.realm)
        env.this_value = this
        env.this_status = "initialized"


class ESConstructor(ESFunction):
    """An ECMAScript function object with ``[[Construct]]``."""

    __slots__ = ()

    def construct(self, args: list[Any], new_target: Any) -> Any:
        """``sec-ecmascript-function-objects-construct-argumentslist-newtarget``."""
        agent = self.realm.agent
        base = self.constructor_kind == "base"
        this: Any = None
        if base:
            this = yield operations.ordinary_create_from_constructor(
                new_target, "%Object.prototype%"
            )
        cx = agent.push_context(self, self.realm)
        try:
            env = self._prepare(cx, new_target)
            node = self.node
            if base:
                self._bind_this(env, this)
                if self.class_fields or self.private_methods:
                    yield initialize_instance_elements(this, self)
            result = Undefined
            if node is None:
                if not base:
                    yield self._default_derived(env, args, new_target)
            else:
                info = function_info(node)
                if info.simple:
                    _instantiate_simple(self, cx, env, info, args)
                else:
                    yield _instantiate(self, cx, env, info, args)
                for statement in node.body.body:
                    completion = EVAL[type(statement)](statement, cx)
                    if type(completion) is GeneratorType:
                        completion = yield completion
                    if type(completion) is Abrupt and completion.kind is RETURN:
                        result = completion.value
                        break
            if isinstance(result, JSObject):
                return result
            if base:
                return this
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()
        # A derived constructor: these errors are of the caller's realm.
        if result is not Undefined:
            raise throw_type_error(
                "Derived constructors may only return object or undefined"
            )
        return env.get_this_binding()

    def _default_derived(
        self, env: FunctionEnvironment, args: list[Any], new_target: Any
    ) -> Any:
        """The implicit constructor of a derived class."""
        parent = yield self.get_prototype_of()
        if not (isinstance(parent, JSObject) and parent.construct is not None):
            raise throw_type_error("Super constructor is not a constructor")
        result = yield parent.construct(args, new_target)
        env.bind_this_value(result)
        yield initialize_instance_elements(result, self)


class ESGeneratorFunction(ESFunction):
    """A generator function or method; it has no ``[[Construct]]``."""

    __slots__ = ()

    def call(self, this: Any, args: list[Any]) -> Any:
        """``EvaluateGeneratorBody``
        (``sec-runtime-semantics-evaluategeneratorbody``): the parameters now,
        the body when the generator is first resumed.
        """
        agent = self.realm.agent
        cx = agent.push_context(self, self.realm)
        try:
            env = self._prepare(cx, Undefined)
            self._bind_this(env, this)
            node = self.node
            info = node.info or function_info(node)
            if info.simple:
                _instantiate_simple(self, cx, env, info, args)
            else:
                yield _instantiate(self, cx, env, info, args)
            prototype = yield operations.get_prototype_from_constructor(
                self, "%GeneratorPrototype%"
            )
            return GeneratorObject(prototype, cx, generator_body(node, cx))
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()


class ESAsyncFunction(ESFunction):
    """An async function, arrow or method; it has no ``[[Construct]]``."""

    __slots__ = ()

    def call(self, this: Any, args: list[Any]) -> Any:
        """``EvaluateAsyncFunctionBody``
        (``sec-runtime-semantics-evaluateasyncfunctionbody``): the promise is
        made before the parameters are evaluated, so that their errors
        reject it.
        """
        agent = self.realm.agent
        cx = agent.push_context(self, self.realm)
        failed = None
        try:
            env = self._prepare(cx, Undefined)
            self._bind_this(env, this)
            node = self.node
            capability = new_intrinsic_promise_capability(self.realm)
            try:
                info = node.info or function_info(node)
                if info.simple:
                    _instantiate_simple(self, cx, env, info, args)
                else:
                    yield _instantiate(self, cx, env, info, args)
            except JSThrow as thrown:
                capture_frames(agent, thrown)
                failed = thrown
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()
        if failed is not None:
            reject_promise(capability.promise, failed.value)
        else:
            yield async_block_start(capability, async_function_body(node, cx), cx)
        return capability.promise


class ESAsyncGeneratorFunction(ESFunction):
    """An async generator function or method; it has no ``[[Construct]]``."""

    __slots__ = ()

    async_generator = True

    def call(self, this: Any, args: list[Any]) -> Any:
        """``EvaluateAsyncGeneratorBody``
        (``sec-runtime-semantics-evaluateasyncgeneratorbody``).
        """
        agent = self.realm.agent
        cx = agent.push_context(self, self.realm)
        try:
            env = self._prepare(cx, Undefined)
            self._bind_this(env, this)
            node = self.node
            info = node.info or function_info(node)
            if info.simple:
                _instantiate_simple(self, cx, env, info, args)
            else:
                yield _instantiate(self, cx, env, info, args)
            prototype = yield operations.get_prototype_from_constructor(
                self, "%AsyncGeneratorPrototype%"
            )
            return AsyncGeneratorObject(prototype, cx, generator_body(node, cx))
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()


def initialize_instance_elements(obj: JSObject, function: ESFunction) -> Any:
    """``InitializeInstanceElements`` (``sec-initializeinstanceelements``);
    classes fill the two lists.
    """
    for method in function.private_methods:
        method.add_to(obj)
    for field in function.class_fields:
        yield field.define_on(obj)


# Instantiation


def _instantiate_simple(
    function: ESFunction, cx: Any, env: Any, info: Any, args: list[Any]
) -> None:
    """``FunctionDeclarationInstantiation`` when the parameters are all
    identifiers, so that nothing here runs JS.
    """
    bindings = env.bindings
    count = len(args)
    for index, name in enumerate(info.param_names):
        value = args[index] if index < count else Undefined
        binding = bindings.get(name)
        if binding is None:
            bindings[name] = Binding(value)
        elif index < count or info.has_duplicates:
            # With duplicates the last parameter wins, given or not.
            binding.value = value
    if info.needs_arguments:
        if function.strict:
            obj = create_unmapped_arguments_object(function.realm, args)
            bindings["arguments"] = Binding(obj, False, False)
        else:
            obj = create_mapped_arguments_object(function, info.param_names, args, env)
            bindings["arguments"] = Binding(obj)
    if info.scope.declares:
        _instantiate_body(function, cx, env, info)


def _instantiate(
    function: ESFunction, cx: Any, env: Any, info: Any, args: list[Any]
) -> Any:
    """``FunctionDeclarationInstantiation`` with patterns, defaults or a rest
    parameter (``sec-functiondeclarationinstantiation``).
    """
    from .patterns import bind_parameters

    if not function.strict and info.has_expressions:
        # A scope of their own for what a direct eval in a default declares.
        env = DeclarativeEnvironment(env)
        cx.lexical_environment = env  # ``var`` still goes to the outer one
    for name in info.param_names:
        if name not in env.bindings:
            env.create_mutable_binding(name)
            if info.has_duplicates:
                env.initialize_binding(name, Undefined)
    if info.needs_arguments:
        obj = create_unmapped_arguments_object(function.realm, args)
        env.bindings["arguments"] = Binding(obj, not function.strict, False)
    yield bind_parameters(
        function.node.params, args, cx, None if info.has_duplicates else env
    )
    _instantiate_body(function, cx, env, info)


def _instantiate_body(function: ESFunction, cx: Any, env: Any, info: Any) -> None:
    """The ``var``, lexical and function declarations of the body."""
    scope = info.scope
    bindings = env.bindings
    if not info.has_expressions:
        var_env = env
        for name in scope.var_names:
            if name not in bindings:
                bindings[name] = Binding(Undefined)
        for declaration in scope.functions:
            if declaration.id.name not in bindings:
                bindings[declaration.id.name] = Binding(Undefined)
    else:
        var_env = DeclarativeEnvironment(env)
        cx.variable_environment = var_env
        names = [f.id.name for f in scope.functions]
        function_names = set(names)
        for name in [*scope.var_names, *names]:
            if name in var_env.bindings:
                continue
            binding = bindings.get(name)
            value = Undefined
            if binding is not None and name not in function_names:
                value = binding.value
            var_env.bindings[name] = Binding(value)
    if scope.annex_b:
        enabled = set()
        parameters = set(info.param_names)
        for declaration in scope.annex_b:
            name = declaration.id.name
            if name in parameters:
                continue
            enabled.add(declaration)
            if name not in var_env.bindings and name != "arguments":
                var_env.bindings[name] = Binding(Undefined)
        cx.annex_b = enabled
    lex_env = var_env
    lexical = scope.lexical_bindings
    if lexical:
        # A sloppy function keeps them apart from its ``var``s, for a direct
        # eval to find the conflicts; with none, no script can tell.
        if not function.strict:
            lex_env = DeclarativeEnvironment(var_env)
        declared = lex_env.bindings
        for name, constant in lexical:
            declared[name] = Binding(None, False, True) if constant else Binding(None)
    cx.lexical_environment = lex_env
    for declaration in scope.functions:
        var_env.bindings[declaration.id.name].value = instantiate_function(
            declaration, cx, lex_env
        )


def declare_lexical(env: Any, declaration: Any) -> None:
    """Make the uninitialized bindings of a ``let``, ``const`` or ``class``."""
    if type(declaration) is nodes.ClassDeclaration:
        env.create_mutable_binding(declaration.id.name)
        return
    from .static import bound_names

    for name in bound_names(declaration):
        if declaration.kind == "const":
            env.create_immutable_binding(name, True)
        else:
            env.create_mutable_binding(name)


def block_instantiation(declarations: tuple[Any, ...], cx: Any, env: Any) -> None:
    """``BlockDeclarationInstantiation`` (``sec-blockdeclarationinstantiation``)."""
    for declaration in declarations:
        if type(declaration) is nodes.FunctionDeclaration:
            name = declaration.id.name
            env.bindings[name] = Binding(instantiate_function(declaration, cx, env))
        else:
            declare_lexical(env, declaration)


# Function objects


#: The class and prototype of functions by ``(async, generator)``.
_KINDS = {
    (False, False): (ESFunction, "%Function.prototype%"),
    (False, True): (ESGeneratorFunction, "%GeneratorFunction.prototype%"),
    (True, False): (ESAsyncFunction, "%AsyncFunction.prototype%"),
    (True, True): (ESAsyncGeneratorFunction, "%AsyncGeneratorFunction.prototype%"),
}


def make_constructor(
    function: ESFunction, writable_prototype: bool = True, prototype: Any = None
) -> None:
    """``MakeConstructor`` (``sec-makeconstructor``)."""
    if prototype is None:
        prototype = JSObject(function.realm.intrinsics["%Object.prototype%"])
        prototype.define_hidden("constructor", function)
    function.properties["prototype"] = PropertyDescriptor(
        prototype, writable_prototype, False, False
    )


def make_generator_prototype(function: ESFunction) -> None:
    """The ``prototype`` of a generator function: what its generators inherit
    from. It has no ``constructor``.
    """
    intrinsic = (
        "%AsyncGeneratorPrototype%"
        if function.async_generator
        else "%GeneratorPrototype%"
    )
    prototype = JSObject(function.realm.intrinsics[intrinsic])
    function.properties["prototype"] = PropertyDescriptor(prototype, True, False, False)


def make_method(function: ESFunction, home_object: JSObject) -> None:
    """``MakeMethod`` (``sec-makemethod``)."""
    function.home_object = home_object


def instantiate_function(
    node: Any, cx: Any, scope: Any, name: str | None = None
) -> ESFunction:
    """The function object of a declaration, an expression or an arrow with
    ``scope`` around it (``sec-runtime-semantics-instantiatefunctionobject``
    and ``sec-runtime-semantics-instantiateordinaryfunctionexpression``).
    """
    info = function_info(node)
    arrow = type(node) is nodes.ArrowFunctionExpression
    ident = node.id
    if ident is not None:
        name = ident.name
        if type(node) is nodes.FunctionExpression:
            scope = DeclarativeEnvironment(scope)
            scope.create_immutable_binding(name, False)
    generator = not arrow and node.generator
    asynchronous = getattr(node, "async")
    kind, intrinsic = _KINDS[asynchronous, generator]
    constructable = not (arrow or generator or asynchronous)
    if constructable:
        kind = ESConstructor
    prototype = cx.realm.intrinsics[intrinsic]
    function = kind(prototype, node, cx, scope, cx.private_environment)
    set_function_length(function, info.length)
    set_function_name(function, name or "")
    if not arrow:
        if generator:
            make_generator_prototype(function)
        elif constructable:
            make_constructor(function)
        if ident is not None and type(node) is nodes.FunctionExpression:
            scope.initialize_binding(name, function)
    return function


def define_method_function(
    node: Any,
    cx: Any,
    home_object: JSObject,
    key: Any,
    prefix: str | None = None,
    prototype: Any = None,
) -> ESFunction:
    """``DefineMethod`` and ``SetFunctionName`` for a method, getter or setter.

    ``key`` is ``None`` when the name is set by the caller.
    """
    kind, intrinsic = _KINDS[getattr(node, "async"), node.generator]
    if prototype is None:
        prototype = cx.realm.intrinsics[intrinsic]
    function = kind(prototype, node, cx, cx.lexical_environment, cx.private_environment)
    make_method(function, home_object)
    set_function_length(function, function_info(node).length)
    if key is not None:
        set_function_name(function, key, prefix)
    if node.generator:
        make_generator_prototype(function)
    return function


def is_anonymous_function_definition(node: Any) -> bool:
    """``IsAnonymousFunctionDefinition``."""
    kind = type(node)
    if kind is nodes.ArrowFunctionExpression:
        return True
    return kind in (nodes.FunctionExpression, nodes.ClassExpression) and node.id is None


def _function_expression(node: Any, cx: Any) -> ESFunction:
    return instantiate_function(node, cx, cx.lexical_environment)


EVAL[nodes.FunctionExpression] = _function_expression
EVAL[nodes.ArrowFunctionExpression] = _function_expression

__all__ += ["block_declarations", "declare_lexical", "initialize_instance_elements"]
