/* Optional native accelerators for YubaLANG's authoritative interpreter.
 *
 * Every helper is a pure fast path: it either produces the exact same value
 * as the Python implementation or returns the exported FALLBACK sentinel so
 * the interpreter runs its normal, source-located Python path.
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>
#include <string.h>

static PyObject *Fallback = NULL;

typedef struct {
    char op;
    int left_is_name;
    int right_is_name;
    PyObject *left;
    PyObject *right;
} ExprPlan;

static void destroy_plan(PyObject *capsule) {
    ExprPlan *plan = (ExprPlan *)PyCapsule_GetPointer(
        capsule, "yubalang.expression_plan"
    );
    if (plan == NULL) {
        PyErr_Clear();
        return;
    }
    Py_XDECREF(plan->left);
    Py_XDECREF(plan->right);
    PyMem_Free(plan);
}

static int is_whitespace(unsigned char value) {
    return value == ' ' || value == '\t' || value == '\r' || value == '\n';
}

static int is_expression_space(unsigned char value) {
    return value == ' ' || value == '\t';
}

static int is_ascii_identifier_start(unsigned char value) {
    return (value >= 'A' && value <= 'Z') ||
           (value >= 'a' && value <= 'z') ||
           value == '_';
}

static int is_ascii_identifier_part(unsigned char value) {
    return is_ascii_identifier_start(value) ||
           (value >= '0' && value <= '9');
}

static PyObject *native_tokenize_line(PyObject *self, PyObject *argument) {
    (void)self;
    if (!PyUnicode_Check(argument)) {
        PyErr_SetString(PyExc_TypeError, "tokenize_line expects a string.");
        return NULL;
    }
    Py_ssize_t length = 0;
    const char *text = PyUnicode_AsUTF8AndSize(argument, &length);
    if (text == NULL) {
        return NULL;
    }
    for (Py_ssize_t index = 0; index < length; index++) {
        unsigned char value = (unsigned char)text[index];
        if (value == '\'' || value == '"' || value == '\\' || value == '#') {
            /* Let the Python shlex path handle quoting and comments. */
            return Py_NewRef(Py_None);
        }
    }
    PyObject *tokens = PyList_New(0);
    if (tokens == NULL) {
        return NULL;
    }
    Py_ssize_t index = 0;
    while (index < length) {
        while (index < length && is_whitespace((unsigned char)text[index])) {
            index++;
        }
        if (index >= length) {
            break;
        }
        Py_ssize_t start = index;
        while (index < length && !is_whitespace((unsigned char)text[index])) {
            index++;
        }
        PyObject *token = PyUnicode_DecodeUTF8(
            text + start, index - start, "strict"
        );
        if (token == NULL) {
            Py_DECREF(tokens);
            return NULL;
        }
        if (PyUnicode_IsIdentifier(token)) {
            PyUnicode_InternInPlace(&token);
        }
        if (PyList_Append(tokens, token) < 0) {
            Py_DECREF(token);
            Py_DECREF(tokens);
            return NULL;
        }
        Py_DECREF(token);
    }
    PyObject *result = PyList_AsTuple(tokens);
    Py_DECREF(tokens);
    return result;
}

static int parse_operand(
    const char **cursor,
    const char *end,
    int *is_name,
    PyObject **result
) {
    const char *position = *cursor;
    while (position < end && is_expression_space((unsigned char)*position)) {
        position++;
    }
    if (position >= end) {
        return 0;
    }
    if (*position == '-' || (*position >= '0' && *position <= '9')) {
        const char *start = position;
        if (*position == '-') {
            position++;
        }
        const char *digits = position;
        while (position < end &&
               *position >= '0' && *position <= '9') {
            position++;
        }
        if (position == digits) {
            return 0;
        }
        if (position < end && is_ascii_identifier_part((unsigned char)*position)) {
            return 0;
        }
        if (position - digits > 1 && *digits == '0') {
            /* Python rejects legacy leading-zero decimal literals. */
            return 0;
        }
        size_t size = (size_t)(position - start);
        char *buffer = (char *)PyMem_Malloc(size + 1);
        if (buffer == NULL) {
            PyErr_NoMemory();
            return -1;
        }
        memcpy(buffer, start, size);
        buffer[size] = '\0';
        PyObject *value = PyLong_FromString(buffer, NULL, 10);
        PyMem_Free(buffer);
        if (value == NULL) {
            PyErr_Clear();
            return 0;
        }
        *is_name = 0;
        *result = value;
        *cursor = position;
        return 1;
    }
    if (is_ascii_identifier_start((unsigned char)*position)) {
        const char *start = position;
        position++;
        while (position < end &&
               is_ascii_identifier_part((unsigned char)*position)) {
            position++;
        }
        size_t size = (size_t)(position - start);
        char *buffer = (char *)PyMem_Malloc(size + 1);
        if (buffer == NULL) {
            PyErr_NoMemory();
            return -1;
        }
        memcpy(buffer, start, size);
        buffer[size] = '\0';
        static const char *const keywords[] = {
            "true", "false", "none", "True", "False", "None",
            "and", "as", "assert", "async", "await", "break", "class",
            "continue", "def", "del", "elif", "else", "except", "finally",
            "for", "from", "global", "if", "import", "in", "is", "lambda",
            "nonlocal", "not", "or", "pass", "raise", "return", "try",
            "while", "with", "yield", NULL
        };
        for (int index = 0; keywords[index] != NULL; index++) {
            if (strcmp(buffer, keywords[index]) == 0) {
                PyMem_Free(buffer);
                return 0;
            }
        }
        PyObject *name = PyUnicode_DecodeASCII(buffer, size, "strict");
        PyMem_Free(buffer);
        if (name == NULL) {
            PyErr_Clear();
            return 0;
        }
        *is_name = 1;
        *result = name;
        *cursor = position;
        return 1;
    }
    return 0;
}

static PyObject *native_compile_expression(PyObject *self, PyObject *argument) {
    (void)self;
    if (!PyUnicode_Check(argument)) {
        PyErr_SetString(PyExc_TypeError, "compile_expression expects a string.");
        return NULL;
    }
    Py_ssize_t length = 0;
    const char *source = PyUnicode_AsUTF8AndSize(argument, &length);
    if (source == NULL) {
        return NULL;
    }
    const char *end = source + length;
    const char *cursor = source;
    int left_is_name = 0;
    PyObject *left = NULL;
    int status = parse_operand(&cursor, end, &left_is_name, &left);
    if (status <= 0) {
        Py_XDECREF(left);
        return Py_NewRef(Py_None);
    }
    while (cursor < end && is_expression_space((unsigned char)*cursor)) {
        cursor++;
    }
    if (cursor >= end) {
        Py_DECREF(left);
        return Py_NewRef(Py_None);
    }
    char op = *cursor;
    if (op != '+' && op != '-' && op != '*') {
        Py_DECREF(left);
        return Py_NewRef(Py_None);
    }
    if (op == '*' && cursor + 1 < end && cursor[1] == '*') {
        Py_DECREF(left);
        return Py_NewRef(Py_None);
    }
    cursor++;
    if (cursor < end && !is_expression_space((unsigned char)*cursor) &&
        !is_ascii_identifier_start((unsigned char)*cursor) &&
        !(*cursor >= '0' && *cursor <= '9') && *cursor != '-') {
        Py_DECREF(left);
        return Py_NewRef(Py_None);
    }
    int right_is_name = 0;
    PyObject *right = NULL;
    status = parse_operand(&cursor, end, &right_is_name, &right);
    if (status <= 0) {
        Py_DECREF(left);
        Py_XDECREF(right);
        return Py_NewRef(Py_None);
    }
    while (cursor < end && is_expression_space((unsigned char)*cursor)) {
        cursor++;
    }
    if (cursor != end) {
        Py_DECREF(left);
        Py_DECREF(right);
        return Py_NewRef(Py_None);
    }
    ExprPlan *plan = PyMem_Malloc(sizeof(ExprPlan));
    if (plan == NULL) {
        Py_DECREF(left);
        Py_DECREF(right);
        return PyErr_NoMemory();
    }
    plan->op = op;
    plan->left_is_name = left_is_name;
    plan->right_is_name = right_is_name;
    plan->left = left;
    plan->right = right;
    PyObject *capsule = PyCapsule_New(
        plan, "yubalang.expression_plan", destroy_plan
    );
    if (capsule == NULL) {
        Py_DECREF(left);
        Py_DECREF(right);
        PyMem_Free(plan);
    }
    return capsule;
}

static int get_scopes(
    PyObject *runtime,
    PyObject **scopes_out,
    Py_ssize_t *start_out
) {
    PyObject *scopes = PyObject_GetAttrString(runtime, "scopes");
    if (scopes == NULL) {
        PyErr_Clear();
        return 0;
    }
    if (!PyList_Check(scopes) || PyList_GET_SIZE(scopes) == 0) {
        Py_DECREF(scopes);
        return 0;
    }
    Py_ssize_t start = 0;
    PyObject *starts = PyObject_GetAttrString(runtime, "function_scope_starts");
    if (starts != NULL) {
        if (PyList_Check(starts) && PyList_GET_SIZE(starts) > 0) {
            PyObject *last = PyList_GET_ITEM(
                starts, PyList_GET_SIZE(starts) - 1
            );
            if (!PyLong_Check(last)) {
                Py_DECREF(starts);
                Py_DECREF(scopes);
                return 0;
            }
            start = PyLong_AsSsize_t(last);
            if (start == -1 && PyErr_Occurred()) {
                PyErr_Clear();
                Py_DECREF(starts);
                Py_DECREF(scopes);
                return 0;
            }
        }
        Py_DECREF(starts);
    } else {
        PyErr_Clear();
    }
    if (start < 0) {
        start = 0;
    }
    *scopes_out = scopes;
    *start_out = start;
    return 1;
}

static PyObject *lookup_in_scopes(
    PyObject *scopes,
    Py_ssize_t start,
    PyObject *name
) {
    Py_ssize_t count = PyList_GET_SIZE(scopes);
    PyObject *local = PyList_GET_ITEM(scopes, count - 1);
    if (!PyDict_Check(local)) {
        return NULL;
    }
    PyObject *variable = PyDict_GetItem(local, name);
    if (variable != NULL) {
        if (!PyDict_Check(variable)) {
            return NULL;
        }
        PyObject *value = PyDict_GetItemString(variable, "value");
        return value == NULL ? NULL : Py_NewRef(value);
    }
    for (Py_ssize_t index = count - 2; index >= start; index--) {
        PyObject *scope = PyList_GET_ITEM(scopes, index);
        if (!PyDict_Check(scope)) {
            return NULL;
        }
        variable = PyDict_GetItem(scope, name);
        if (variable != NULL) {
            if (!PyDict_Check(variable)) {
                return NULL;
            }
            PyObject *value = PyDict_GetItemString(variable, "value");
            return value == NULL ? NULL : Py_NewRef(value);
        }
    }
    if (start > 0) {
        PyObject *global = PyList_GET_ITEM(scopes, 0);
        if (!PyDict_Check(global)) {
            return NULL;
        }
        variable = PyDict_GetItem(global, name);
        if (variable != NULL) {
            if (!PyDict_Check(variable)) {
                return NULL;
            }
            PyObject *value = PyDict_GetItemString(variable, "value");
            return value == NULL ? NULL : Py_NewRef(value);
        }
    }
    return NULL;
}

static int operand_value(
    int is_name,
    PyObject *operand,
    PyObject *scopes,
    Py_ssize_t start,
    PyObject **value_out
) {
    if (is_name) {
        PyObject *value = lookup_in_scopes(scopes, start, operand);
        if (value == NULL) {
            return 0;
        }
        *value_out = value;
        return 1;
    }
    *value_out = Py_NewRef(operand);
    return 1;
}

static PyObject *native_eval_expression(
    PyObject *self, PyObject *args
) {
    (void)self;
    PyObject *capsule = NULL;
    PyObject *runtime = NULL;
    if (!PyArg_ParseTuple(args, "OO", &capsule, &runtime)) {
        return NULL;
    }
    ExprPlan *plan = (ExprPlan *)PyCapsule_GetPointer(
        capsule, "yubalang.expression_plan"
    );
    if (plan == NULL) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    PyObject *scopes = NULL;
    Py_ssize_t start = 0;
    if (!get_scopes(runtime, &scopes, &start)) {
        return Py_NewRef(Fallback);
    }
    PyObject *left = NULL;
    PyObject *right = NULL;
    PyObject *result = NULL;
    if (!operand_value(
            plan->left_is_name, plan->left, scopes, start, &left
        )) {
        goto done;
    }
    if (!operand_value(
            plan->right_is_name, plan->right, scopes, start, &right
        )) {
        goto done;
    }
    if (!PyLong_CheckExact(left) || !PyLong_CheckExact(right)) {
        goto done;
    }
    int left_overflow = 0;
    int right_overflow = 0;
    long long left_value = PyLong_AsLongLongAndOverflow(left, &left_overflow);
    long long right_value = PyLong_AsLongLongAndOverflow(right, &right_overflow);
    if (!left_overflow && !right_overflow &&
        left_value == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        left_overflow = 1;
    }
    if (!left_overflow && !right_overflow &&
        right_value == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        right_overflow = 1;
    }
    if (!left_overflow && !right_overflow) {
        long long computed = 0;
        int overflow = 0;
        if (plan->op == '+') {
            overflow = __builtin_add_overflow(
                left_value, right_value, &computed
            );
        } else if (plan->op == '-') {
            overflow = __builtin_sub_overflow(
                left_value, right_value, &computed
            );
        } else if (plan->op == '*') {
            overflow = __builtin_mul_overflow(
                left_value, right_value, &computed
            );
        } else {
            goto done;
        }
        if (!overflow) {
            result = PyLong_FromLongLong(computed);
            goto done;
        }
    }
    /* Arbitrary-precision integers use Python's exact numeric operations. */
    if (plan->op == '+') {
        result = PyNumber_Add(left, right);
    } else if (plan->op == '-') {
        result = PyNumber_Subtract(left, right);
    } else if (plan->op == '*') {
        result = PyNumber_Multiply(left, right);
    }
    if (result == NULL) {
        PyErr_Clear();
    }
done:
    Py_XDECREF(left);
    Py_XDECREF(right);
    Py_DECREF(scopes);
    if (result == NULL) {
        return Py_NewRef(Fallback);
    }
    return result;
}

static int find_variable_scope(
    PyObject *scopes,
    Py_ssize_t start,
    PyObject *name,
    PyObject **scope_out,
    PyObject **variable_out
) {
    Py_ssize_t count = PyList_GET_SIZE(scopes);
    for (Py_ssize_t index = count - 1; index >= start; index--) {
        PyObject *scope = PyList_GET_ITEM(scopes, index);
        if (!PyDict_Check(scope)) {
            return 0;
        }
        PyObject *variable = PyDict_GetItem(scope, name);
        if (variable != NULL) {
            *scope_out = scope;
            *variable_out = variable;
            return 1;
        }
    }
    if (start > 0) {
        PyObject *global = PyList_GET_ITEM(scopes, 0);
        if (!PyDict_Check(global)) {
            return 0;
        }
        PyObject *variable = PyDict_GetItem(global, name);
        if (variable != NULL) {
            *scope_out = global;
            *variable_out = variable;
            return 1;
        }
    }
    return 0;
}

static PyObject *native_assign_variable(
    PyObject *self, PyObject *args
) {
    (void)self;
    PyObject *runtime = NULL;
    PyObject *name = NULL;
    PyObject *value = NULL;
    if (!PyArg_ParseTuple(args, "OOO", &runtime, &name, &value)) {
        return NULL;
    }
    if (!PyUnicode_Check(name) || !PyLong_CheckExact(value)) {
        return Py_NewRef(Fallback);
    }
    PyObject *profiler = PyObject_GetAttrString(runtime, "profiler");
    if (profiler == NULL) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    int profiler_active = profiler != Py_None;
    Py_DECREF(profiler);
    if (profiler_active) {
        return Py_NewRef(Fallback);
    }
    PyObject *constants = PyObject_GetAttrString(runtime, "constants");
    if (constants == NULL) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    int contains = PySequence_Contains(constants, name);
    Py_DECREF(constants);
    if (contains != 0) {
        if (contains < 0) {
            PyErr_Clear();
        }
        return Py_NewRef(Fallback);
    }
    PyObject *scopes = NULL;
    Py_ssize_t start = 0;
    if (!get_scopes(runtime, &scopes, &start)) {
        return Py_NewRef(Fallback);
    }
    PyObject *scope = NULL;
    PyObject *variable = NULL;
    if (!find_variable_scope(
            scopes, start, name, &scope, &variable
        ) || !PyDict_Check(variable)) {
        Py_DECREF(scopes);
        return Py_NewRef(Fallback);
    }
    PyObject *type = PyDict_GetItemString(variable, "type");
    if (type == NULL || !PyUnicode_Check(type) ||
        PyUnicode_CompareWithASCIIString(type, "int") != 0) {
        Py_DECREF(scopes);
        return Py_NewRef(Fallback);
    }
    PyObject *updated = PyDict_New();
    if (updated == NULL) {
        Py_DECREF(scopes);
        return NULL;
    }
    if (PyDict_SetItemString(updated, "type", type) < 0 ||
        PyDict_SetItemString(updated, "value", value) < 0 ||
        PyDict_SetItem(scope, name, updated) < 0) {
        Py_DECREF(updated);
        Py_DECREF(scopes);
        return NULL;
    }
    Py_DECREF(updated);
    Py_DECREF(scopes);
    return Py_NewRef(Py_True);
}

static int is_simple_collection_type(PyObject *type) {
    if (!PyUnicode_Check(type)) {
        return 0;
    }
    const char *name = PyUnicode_AsUTF8(type);
    if (name == NULL) {
        PyErr_Clear();
        return 0;
    }
    static const char *const simple_types[] = {
        "int", "float", "string", "bool", "list", "dict", "set",
        "tuple", "bytes", "bytearray", "pointer", "none", NULL
    };
    for (int index = 0; simple_types[index] != NULL; index++) {
        if (strcmp(name, simple_types[index]) == 0) {
            return 1;
        }
    }
    return 0;
}

static PyObject *native_append_collection(
    PyObject *self, PyObject *args
) {
    (void)self;
    PyObject *runtime = NULL;
    PyObject *container = NULL;
    PyObject *value = NULL;
    if (!PyArg_ParseTuple(args, "OOO", &runtime, &container, &value)) {
        return NULL;
    }
    if (!PyList_CheckExact(container)) {
        return Py_NewRef(Fallback);
    }
    PyObject *maximum = PyObject_GetAttrString(runtime, "max_collection_size");
    if (maximum == NULL || !PyLong_Check(maximum)) {
        PyErr_Clear();
        Py_XDECREF(maximum);
        return Py_NewRef(Fallback);
    }
    Py_ssize_t limit = PyLong_AsSsize_t(maximum);
    Py_DECREF(maximum);
    if (limit == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    Py_ssize_t length = PyList_GET_SIZE(container);
    if (length + 1 > limit) {
        return Py_NewRef(Fallback);
    }
    PyObject *scopes = PyObject_GetAttrString(runtime, "scopes");
    if (scopes == NULL || !PyList_Check(scopes)) {
        PyErr_Clear();
        Py_XDECREF(scopes);
        return Py_NewRef(Fallback);
    }
    Py_ssize_t scope_count = PyList_GET_SIZE(scopes);
    for (Py_ssize_t index = 0; index < scope_count; index++) {
        PyObject *scope = PyList_GET_ITEM(scopes, index);
        if (!PyDict_Check(scope)) {
            Py_DECREF(scopes);
            return Py_NewRef(Fallback);
        }
        Py_ssize_t position = 0;
        PyObject *key = NULL;
        PyObject *variable = NULL;
        while (PyDict_Next(scope, &position, &key, &variable)) {
            if (!PyDict_Check(variable)) {
                Py_DECREF(scopes);
                return Py_NewRef(Fallback);
            }
            PyObject *type = PyDict_GetItemString(variable, "type");
            if (type == NULL || !is_simple_collection_type(type)) {
                Py_DECREF(scopes);
                return Py_NewRef(Fallback);
            }
        }
    }
    Py_DECREF(scopes);
    if (PyList_Append(container, value) < 0) {
        return NULL;
    }
    return Py_NewRef(Py_True);
}

static PyObject *native_get_index(
    PyObject *self, PyObject *args
) {
    (void)self;
    PyObject *container = NULL;
    PyObject *index_value = NULL;
    if (!PyArg_ParseTuple(args, "OO", &container, &index_value)) {
        return NULL;
    }
    if (!PyLong_CheckExact(index_value)) {
        return Py_NewRef(Fallback);
    }
    if (!(PyList_CheckExact(container) || PyTuple_CheckExact(container) ||
          PyUnicode_CheckExact(container) || PyBytes_CheckExact(container) ||
          PyByteArray_CheckExact(container))) {
        return Py_NewRef(Fallback);
    }
    Py_ssize_t index = PyLong_AsSsize_t(index_value);
    if (index == -1 && PyErr_Occurred()) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    Py_ssize_t length = PySequence_Size(container);
    if (length < 0) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    if (index < 0) {
        index += length;
    }
    if (index < 0 || index >= length) {
        return Py_NewRef(Fallback);
    }
    if (PyList_CheckExact(container)) {
        return Py_NewRef(PyList_GET_ITEM(container, index));
    }
    if (PyTuple_CheckExact(container)) {
        return Py_NewRef(PyTuple_GET_ITEM(container, index));
    }
    PyObject *result = PySequence_GetItem(container, index);
    if (result == NULL) {
        PyErr_Clear();
        return Py_NewRef(Fallback);
    }
    return result;
}

static PyObject *native_loop_count(
    PyObject *self, PyObject *argument
) {
    (void)self;
    if (PyLong_CheckExact(argument)) {
        return Py_NewRef(argument);
    }
    return Py_NewRef(Fallback);
}

static PyMethodDef NativeMethods[] = {
    {"tokenize_line", native_tokenize_line, METH_O,
     "Fast-path line tokenization; returns None for shlex fallback."},
    {"compile_expression", native_compile_expression, METH_O,
     "Compile a simple binary arithmetic expression plan, or None."},
    {"eval_expression", native_eval_expression, METH_VARARGS,
     "Evaluate a compiled plan or return FALLBACK."},
    {"assign_variable", native_assign_variable, METH_VARARGS,
     "Fast int assignment or return FALLBACK."},
    {"append_collection", native_append_collection, METH_VARARGS,
     "Fast unconstrained list append or return FALLBACK."},
    {"get_index", native_get_index, METH_VARARGS,
     "Fast sequence indexing or return FALLBACK."},
    {"loop_count", native_loop_count, METH_O,
     "Validate counted-loop integer values or return FALLBACK."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef NativeModule = {
    PyModuleDef_HEAD_INIT,
    "_native",
    "Optional native accelerators for YubaLANG.",
    -1,
    NativeMethods
};

PyMODINIT_FUNC PyInit__native(void) {
    PyObject *module = PyModule_Create(&NativeModule);
    if (module == NULL) {
        return NULL;
    }
    Fallback = PyObject_CallNoArgs((PyObject *)&PyBaseObject_Type);
    if (Fallback == NULL) {
        Py_DECREF(module);
        return NULL;
    }
    if (PyModule_AddObject(module, "FALLBACK", Py_NewRef(Fallback)) < 0) {
        Py_DECREF(Fallback);
        Py_DECREF(module);
        return NULL;
    }
    if (PyModule_AddStringConstant(module, "version", "1") < 0) {
        Py_DECREF(Fallback);
        Py_DECREF(module);
        return NULL;
    }
    return module;
}
