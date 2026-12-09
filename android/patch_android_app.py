#!/usr/bin/env python3
"""Patch MaaFwApp checkout during Android CI build for MAPQT (Project QT):
1. Install Vietnamese UI strings (values-vi/strings.xml) and register `vi` & `zh-TW` in locales_config.xml.
2. Extend AppLocales.kt & SettingsScreen.kt to support Vietnamese (`vi`) and Traditional Chinese (`zh-TW`).
3. Default in-app update source from MirrorChyan to GitHub Releases.
4. Allow BUILD_VERSION_CODE to override gitVersionCode() for monotonic release versionCodes.
5. Enable native portrait (720x1280 / 1080x1920) virtual displays and portrait fullscreen preview.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path


def replace_exact(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        print(f"[skip] {label} already applied in {path.name}")
        return
    if old not in text:
        raise RuntimeError(f"Expected snippet not found for {label} in {path}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"[ok]   {label} -> {path.name}")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <maafwapp_dir>")

    maafwapp = Path(sys.argv[1]).resolve()
    mapqt_android = Path(__file__).resolve().parent

    # 1. Copy Vietnamese strings.xml
    vi_src = mapqt_android / "res" / "values-vi" / "strings.xml"
    vi_dst = maafwapp / "app" / "src" / "main" / "res" / "values-vi" / "strings.xml"
    vi_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(vi_src, vi_dst)
    print(f"[ok]   Installed {vi_dst.relative_to(maafwapp)}")

    # 2. Register `vi` and `zh-TW` in locales_config.xml
    replace_exact(
        maafwapp / "app" / "src" / "main" / "res" / "xml" / "locales_config.xml",
        '    <locale android:name="zh" />\n    <locale android:name="en" />',
        '    <locale android:name="vi" />\n    <locale android:name="en" />\n    <locale android:name="zh-TW" />\n    <locale android:name="zh" />',
        "locales_config vi/zh-TW",
    )

    # 3. Extend AppLanguagePolicy.projectLocaleTag in AppLocales.kt
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "i18n" / "AppLocales.kt",
        '''    fun projectLocaleTag(appLocaleTag: String?, systemLocaleTag: String): String {
        val requested = appLocaleTag?.takeIf { it.isNotBlank() } ?: systemLocaleTag
        val language = requested.replace('_', '-').substringBefore('-').lowercase()
        return if (language == "en") "en" else "zh-CN"
    }''',
        '''    fun projectLocaleTag(appLocaleTag: String?, systemLocaleTag: String): String {
        val requested = appLocaleTag?.takeIf { it.isNotBlank() } ?: systemLocaleTag
        val normalized = requested.replace('_', '-').lowercase()
        val language = normalized.substringBefore('-')
        return when {
            language == "vi" -> "vi-VN"
            language == "en" -> "en"
            language == "zh" -> "zh-TW"
            else -> "en"
        }
    }''',
        "AppLocales projectLocaleTag vi/en/zh-TW",
    )

    # 4. Add Tiếng Việt & 繁體中文 choices in SettingsScreen.kt
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "ui" / "settings" / "SettingsScreen.kt",
        '''    val options = listOf<Pair<String?, String>>(
        null to stringResource(R.string.settings_follow_system),
        "zh-CN" to "简体中文",
        "en" to "English",
    )
    // 选中态用本地 state 立即回显：切到效果相同的档位（如 跟随系统(中文) ↔ 简体中文）
    // 不触发 Activity 重建，重新读 AppLocales 的时机不会到来
    var selectedTag by remember {
        mutableStateOf(
            when (val tag = AppLocales.currentTag()) {
                null -> null
                else -> if (tag.startsWith("zh")) "zh-CN" else "en"
            },
        )
    }''',
        '''    val options = listOf<Pair<String?, String>>(
        null to stringResource(R.string.settings_follow_system),
        "vi" to "Tiếng Việt",
        "en" to "English",
        "zh-TW" to "繁體中文",
    )
    // 选中态用本地 state 立即回显：切到效果相同的档位（如 跟随系统(中文) ↔ 繁體中文）
    // 不触发 Activity 重建，重新读 AppLocales 的时机不会到来
    var selectedTag by remember {
        mutableStateOf(
            when (val tag = AppLocales.currentTag()) {
                null -> null
                else -> when {
                    tag.startsWith("vi") -> "vi"
                    tag.startsWith("zh") -> "zh-TW"
                    else -> "en"
                }
            },
        )
    }''',
        "SettingsScreen Tiếng Việt & 繁體中文 options",
    )

    # 5. Default in-app update source to GitHub Releases (instead of MirrorChyan)
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "settings" / "AppSettings.kt",
        '''    @PrefKey(default = "MIRRORCHYAN")
    val updateSource: String = "MIRRORCHYAN",''',
        '''    @PrefKey(default = "GITHUB")
    val updateSource: String = "GITHUB",''',
        "AppSettings default GITHUB updateSource",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "settings" / "SettingsContracts.kt",
        "    val updateSource: UpdateSource = UpdateSource.MIRRORCHYAN,",
        "    val updateSource: UpdateSource = UpdateSource.GITHUB,",
        "SettingsContracts default GITHUB updateSource",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "settings" / "AppSettingsManager.kt",
        "runCatching { UpdateSource.valueOf(raw) }.getOrDefault(UpdateSource.MIRRORCHYAN)",
        "runCatching { UpdateSource.valueOf(raw) }.getOrDefault(UpdateSource.GITHUB)",
        "AppSettingsManager fallback GITHUB updateSource",
    )

    # 6. Support BUILD_VERSION_CODE override for monotonic Android release versionCode
    replace_exact(
        maafwapp / "build-logic" / "convention" / "src" / "main" / "kotlin" / "com" / "aliothmoon" / "maafw" / "gradle" / "AndroidApplicationConventionPlugin.kt",
        "                versionCode = gitVersionCode()",
        '                versionCode = textSetting("build.versionCode", "BUILD_VERSION_CODE")?.toIntOrNull() ?: gitVersionCode()',
        "AndroidApplicationConventionPlugin BUILD_VERSION_CODE",
    )

    # 7. Allow portrait virtual display presets in Gradle BuildProfile validation
    replace_exact(
        maafwapp / "build-logic" / "convention" / "src" / "main" / "kotlin" / "com" / "aliothmoon" / "maafw" / "gradle" / "BuildProfile.kt",
        '''    require(width > height) { "display.presets[] must be landscape, got ${width}x$height" }
    require(dpi in PRESET_DPI_RANGE) { "display.presets[].dpi must be within $PRESET_DPI_RANGE, got $dpi" }
    val label = text("label") ?: "${height}P"''',
        '''    require(width > 0 && height > 0) { "display.presets[] dimensions must be positive, got ${width}x$height" }
    require(dpi in PRESET_DPI_RANGE) { "display.presets[].dpi must be within $PRESET_DPI_RANGE, got $dpi" }
    val label = text("label") ?: "${minOf(width, height)}P"''',
        "BuildProfile portrait preset support",
    )

    # 8. Update fallback virtual display config & built-in presets to portrait 720x1280 / 1080x1920
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "constant" / "DefaultDisplayConfig.kt",
        '''    const val WIDTH = 1280
    const val HEIGHT = 720
    const val DPI = 240''',
        '''    const val WIDTH = 720
    const val HEIGHT = 1280
    const val DPI = 240''',
        "DefaultDisplayConfig portrait fallback",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "runner" / "DisplayResolution.kt",
        '''    val builtIn: List<ResolutionPreset> = listOf(
        ResolutionPreset("720P", DisplayResolution(1280, 720), 240),
        ResolutionPreset("1080P", DisplayResolution(1920, 1080), 280),
    )''',
        '''    val builtIn: List<ResolutionPreset> = listOf(
        ResolutionPreset("720P", DisplayResolution(720, 1280), 240),
        ResolutionPreset("1080P", DisplayResolution(1080, 1920), 320),
    )''',
        "DisplayResolution portrait builtIn presets",
    )

    # 9. Portrait idle placeholder aspect ratio & orientation-aware FullscreenPreview
    tasks_preview = (
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "ui" / "tasks" / "TasksPreviewSection.kt"
    )
    replace_exact(
        tasks_preview,
        "        val aspect = resolution?.aspectRatio ?: (16f / 9f)",
        "        val aspect = resolution?.aspectRatio ?: (9f / 16f)",
        "TasksPreviewSection idle portrait aspect ratio",
    )
    replace_exact(
        tasks_preview,
        '''    DisposableEffect(activity) {
        val original = activity?.requestedOrientation
        if (activity?.resources?.configuration?.orientation != Configuration.ORIENTATION_LANDSCAPE) {
            activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        }
        onDispose { if (original != null) activity.requestedOrientation = original }
    }''',
        '''    val isPortraitDisplay = resolution.height > resolution.width
    DisposableEffect(activity, isPortraitDisplay) {
        val original = activity?.requestedOrientation
        val targetConfig = if (isPortraitDisplay) {
            Configuration.ORIENTATION_PORTRAIT
        } else {
            Configuration.ORIENTATION_LANDSCAPE
        }
        val targetRequest = if (isPortraitDisplay) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
        } else {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        }
        if (activity?.resources?.configuration?.orientation != targetConfig) {
            activity?.requestedOrientation = targetRequest
        }
        onDispose { if (original != null) activity.requestedOrientation = original }
    }''',
        "TasksPreviewSection orientation-aware FullscreenPreview",
    )

    # 10. Install multi-threaded (8-stream HTTP/1.1 Range) OkHttpUpdateDownloader
    dl_src = mapqt_android / "overrides" / "OkHttpUpdateDownloader.kt"
    dl_dst = maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "update" / "OkHttpUpdateDownloader.kt"
    if not dl_dst.is_file() or "class OkHttpUpdateDownloader" not in dl_dst.read_text(encoding="utf-8"):
        raise RuntimeError(f"Expected upstream OkHttpUpdateDownloader.kt not found at {dl_dst}")
    shutil.copy2(dl_src, dl_dst)
    print(f"[ok]   Installed multi-stream downloader -> {dl_dst.relative_to(maafwapp)}")

    # 11. Disable R8 minification on release builds (~2+ min faster Gradle build; negligible APK size delta)
    replace_exact(
        maafwapp / "build-logic" / "convention" / "src" / "main" / "kotlin" / "com" / "aliothmoon" / "maafw" / "gradle" / "AndroidApplicationConventionPlugin.kt",
        "                    isMinifyEnabled = true",
        "                    isMinifyEnabled = false",
        "AndroidApplicationConventionPlugin disable R8 minification",
    )

    # 12. Read runtime versionCode & versionName from PackageInfo (enables 30s asset-only APK repacking
    #     while keeping PiInstaller unpack detection, OTA version comparison, and About UI accurate)
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "di" / "ProjectModule.kt",
        "            versionCode = BuildConfig.VERSION_CODE,",
        """            versionCode = runCatching {
                androidx.core.content.pm.PackageInfoCompat.getLongVersionCode(
                    androidContext().packageManager.getPackageInfo(androidContext().packageName, 0),
                ).toInt()
            }.getOrDefault(BuildConfig.VERSION_CODE),""",
        "ProjectModule runtime PackageInfo versionCode",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "di" / "ViewModelModule.kt",
        """            updateDownloader = get(),
            apkInstaller = get(),
        )""",
        """            updateDownloader = get(),
            apkInstaller = get(),
            currentVersion = runCatching {
                androidContext().packageManager.getPackageInfo(androidContext().packageName, 0)
                    .versionName?.takeIf { it.isNotBlank() }
            }.getOrNull() ?: com.aliothmoon.maafw.BuildConfig.VERSION_NAME,
        )""",
        "ViewModelModule runtime PackageInfo currentVersion",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "ui" / "home" / "HomeScreen.kt",
        "        MaaInfoRow(stringResource(R.string.settings_version), BuildConfig.VERSION_NAME)",
        """        val installedVersion = remember(context) {
            runCatching {
                context.packageManager.getPackageInfo(context.packageName, 0)
                    .versionName?.takeIf { it.isNotBlank() }
            }.getOrNull() ?: BuildConfig.VERSION_NAME
        }
        MaaInfoRow(stringResource(R.string.settings_version), installedVersion)""",
        "HomeScreen runtime PackageInfo versionName",
    )
    replace_exact(
        maafwapp / "app" / "src" / "main" / "java" / "com" / "aliothmoon" / "maafw" / "ui" / "settings" / "SettingsScreen.kt",
        """        if (BuildConfig.MAFW_PROJECT_VERSION.isNotEmpty()) {
            VersionRow(
                label = stringResource(R.string.settings_version_of, appLabel),
                value = BuildConfig.MAFW_PROJECT_VERSION,
                icon = MaaIcons.ProjectVersion,
            )
        }""",
        """        val installedVersion = remember(context) {
            runCatching {
                context.packageManager.getPackageInfo(context.packageName, 0)
                    .versionName?.takeIf { it.isNotBlank() }
            }.getOrNull() ?: BuildConfig.MAFW_PROJECT_VERSION
        }
        if (installedVersion.isNotEmpty()) {
            VersionRow(
                label = stringResource(R.string.settings_version_of, appLabel),
                value = installedVersion,
                icon = MaaIcons.ProjectVersion,
            )
        }""",
        "SettingsScreen runtime PackageInfo versionName",
    )

    print("All MAPQT Android shell patches applied cleanly!")


if __name__ == "__main__":
    main()
