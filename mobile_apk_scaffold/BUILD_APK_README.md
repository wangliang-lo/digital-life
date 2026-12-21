# 小鱼原生 Android APK 打包指南 / Xiaoyu Android APK Build Guide

本脚手架基于标准开源 **Apache-2.0 的 Capacitor 6** 独立编写（`license: MIT`），可将移动端 Web UI 打包为原生 Android APK（包名 `life.xiaoyu.mobile`）。

This scaffold is independently authored using open-source **Capacitor 6 (Apache-2.0)** and licensed under **MIT**. It wraps your mobile web UI into a native Android APK (`life.xiaoyu.mobile`) with zero heavy local IDE required when built in GitHub Actions.

---

## 一、云端零安装编译（推荐，约 4 分钟 / Cloud Build, No Android Studio）

1. 将本目录 `mobile_apk_scaffold/` 放入你的 GitHub 仓库根目录（或按需调整 `working-directory`）。
2. 将 `mobile_apk_scaffold/build_android_apk.yml` 复制到 `.github/workflows/build_android_apk.yml`。
3. 确保最新前端页面（如 `mobile_app_ui.html`）位于 `mobile_apk_scaffold/` 的上一级目录，或已同步至 `mobile_apk_scaffold/www/index.html`。
4. 在 GitHub 仓库页面打开 **Actions → Build Xiaoyu Android Debug APK → Run workflow**，填入可选 `app_version` 后点击运行。
5. 等待约 4 分钟，在运行详情页底部 **Artifacts** 下载 `xiaoyu-beta-debug-apk`（解压即得 `xiaoyu-beta-debug.apk`），直接发送到安卓手机安装即可。
6. 首次启动 App 时，将服务端地址设置为你的 `<YOUR_SERVER_URL>`（支持 `https://` 与内测阶段 HTTP 明文流量）。

### English Quick Steps
1. Place `mobile_apk_scaffold/` inside your GitHub repository.
2. Copy `build_android_apk.yml` to `.github/workflows/build_android_apk.yml`.
3. Put your latest frontend HTML at `../mobile_app_ui.html` (or directly at `www/index.html`).
4. Trigger **Actions → Build Xiaoyu Android Debug APK → Run workflow**.
5. Download `xiaoyu-beta-debug.apk` from **Artifacts** and install on Android.
6. Point the app backend endpoint to `<YOUR_SERVER_URL>`.

---

## 二、本机编译步骤（Local Build）

前置依赖 / Prerequisites：Node.js 20/22、JDK 17、Android SDK（含 Command-Line Tools 与 Build-Tools）。

```bash
cd mobile_apk_scaffold
npm install
npm run sync:web -- --src ../mobile_app_ui.html
npm run android:init
npm run android:sync
npm run apk:debug
```

构建产物位置 / Output APK:
`mobile_apk_scaffold/android/app/build/outputs/apk/debug/app-debug.apk`

---

## 三、核心配置说明 / Key Configuration

- **`appId`**: `life.xiaoyu.mobile` | **`appName`**: `小鱼` | **`webDir`**: `www`
- **网络策略 / Networking**: `androidScheme: "http"`、`cleartext: true`、`android:usesCleartextTraffic="true"`（避免内测阶段 HTTP `<YOUR_SERVER_URL>` 被 Android Mixed-Content 拦截，同时兼容 HTTPS）。
- **系统权限 / Permissions**: `scripts/prepare-android.mjs` 会幂等注入 `android.permission.INTERNET` 与 `android.permission.POST_NOTIFICATIONS`（Android 13+ 锁屏通知）。
- **UI 与插件 / Plugins**: `Keyboard` (`resize: "body"`), `StatusBar` (`DARK`, `#111318`), `LocalNotifications`。
