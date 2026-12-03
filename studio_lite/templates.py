"""Live templates: type an abbreviation and press Tab (like Android Studio).

In a template, $END$ is where the cursor goes, $CLASS$ the file's class name, and a line break keeps the
indentation of the line the template was typed on. Imports a template needs are added when they're missing."""

import os
import re

KOTLIN = {
    "logd": ('Log.d(TAG, "$END$")', ["android.util.Log"]),
    "loge": ('Log.e(TAG, "$END$")', ["android.util.Log"]),
    "logi": ('Log.i(TAG, "$END$")', ["android.util.Log"]),
    "logw": ('Log.w(TAG, "$END$")', ["android.util.Log"]),
    "tag": ('private const val TAG = "$CLASS$"$END$', []),
    "toast": ('Toast.makeText(this, "$END$", Toast.LENGTH_SHORT).show()', ["android.widget.Toast"]),
    "comp": ("@Composable\nfun $END$() {\n    \n}", ["androidx.compose.runtime.Composable"]),
    "prev": ("@Preview(showBackground = true)\n@Composable\nfun $CLASS$Preview() {\n    $END$\n}",
             ["androidx.compose.runtime.Composable", "androidx.compose.ui.tooling.preview.Preview"]),
    "vm": ("class $CLASS$ : ViewModel() {\n    $END$\n}", ["androidx.lifecycle.ViewModel"]),
    "fori": ("for (i in 0 until $END$) {\n    \n}", []),
    "iter": ("for (item in $END$) {\n    \n}", []),
    "ifn": ("if ($END$ == null) {\n    \n}", []),
    "inn": ("if ($END$ != null) {\n    \n}", []),
    "todo": ("// TODO: $END$", []),
    "lazy": ("private val $END$ by lazy {\n    \n}", []),
    "const": ("private const val $END$ = ", []),
    "launch": ("lifecycleScope.launch {\n    $END$\n}", ["androidx.lifecycle.lifecycleScope", "kotlinx.coroutines.launch"]),
}
JAVA = {
    "logd": ('Log.d(TAG, "$END$");', ["android.util.Log"]),
    "loge": ('Log.e(TAG, "$END$");', ["android.util.Log"]),
    "logi": ('Log.i(TAG, "$END$");', ["android.util.Log"]),
    "tag": ('private static final String TAG = "$CLASS$";$END$', []),
    "toast": ('Toast.makeText(this, "$END$", Toast.LENGTH_SHORT).show();', ["android.widget.Toast"]),
    "sout": ("System.out.println($END$);", []),
    "fori": ("for (int i = 0; i < $END$; i++) {\n    \n}", []),
    "todo": ("// TODO: $END$", []),
}
XML = {
    "tv": ('<TextView\n    android:layout_width="wrap_content"\n    android:layout_height="wrap_content"\n'
           '    android:text="$END$" />', []),
    "btn": ('<Button\n    android:id="@+id/$END$"\n    android:layout_width="wrap_content"\n'
            '    android:layout_height="wrap_content"\n    android:text="" />', []),
    "iv": ('<ImageView\n    android:layout_width="wrap_content"\n    android:layout_height="wrap_content"\n'
           '    android:src="$END$"\n    android:contentDescription="" />', []),
}
BY_EXT = {".kt": KOTLIN, ".kts": KOTLIN, ".java": JAVA, ".xml": XML}


def templates_for(path):
    return BY_EXT.get(os.path.splitext(path)[1].lower(), {})


def expand(path, abbreviation, indent):
    """(text, cursor offset in text, imports) for an abbreviation, or None."""
    entry = templates_for(path).get(abbreviation)
    if not entry:
        return None
    body, imports = entry
    cls = re.sub(r"\W", "", os.path.splitext(os.path.basename(path))[0]) or "Main"
    body = body.replace("$CLASS$", cls).replace("\n", "\n" + indent)
    cursor = body.find("$END$")
    return body.replace("$END$", ""), max(cursor, 0), imports


def missing_imports(text, imports, java=False):
    """Import lines to add (with the right syntax), for imports the file doesn't have yet."""
    lines = []
    for imp in imports:
        if not re.search(r"^\s*import\s+%s\s*;?\s*$" % re.escape(imp), text, re.M):
            lines.append("import %s%s" % (imp, ";" if java else ""))
    return lines


def import_insert_line(text):
    """1-based line after which new imports go: after the last import, else after the package line."""
    last_import, package = 0, 0
    for i, line in enumerate(text.split("\n"), 1):
        s = line.strip()
        if s.startswith("import "):
            last_import = i
        elif s.startswith("package "):
            package = i
        elif s and not s.startswith(("//", "/*", "*", "@file")) and (last_import or package):
            break
    return last_import or package
