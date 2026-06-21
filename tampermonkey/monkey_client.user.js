// ==UserScript==
// @name         Monkey Proxy Client
// @namespace    http://tampermonkey.net/
// @version      2.2
// @description  通过WebSocket与PC代理通信，所有配置项集中在 CONFIG 对象中
// @author       AI Assistant
// @match        *://*/*
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @run-at       document-idle
// ==/UserScript==

(function() {
    'use strict';

    // ========================================================================
    //  CONFIG — 所有可配置项集中在这里
    // ========================================================================
    const CONFIG = {

        // ---- 连接 ----
        wsUrl: 'ws://localhost:8765',

        // ---- 网址监听 ----
        // 空数组 = 监听所有网址；设置为 ['https://chat.deepseek.com', 'https://claude.ai'] 则只监听指定前缀
        monitoredUrls: loadMonitoredUrls(),

        // ---- 输入框选择器（按优先级查找） ----
        inputSelectors: [
            '[data-id="root"] textarea',
            '#prompt-textarea',
            '.ProseMirror[contenteditable="true"]',
            '[role="textbox"]',
            '[data-placeholder] textarea',
            '[data-placeholder][contenteditable="true"]',
            '.chat-input textarea',
            '.message-input textarea',
            '.input-box textarea',
            '.composer textarea',
            'textarea:not([aria-hidden="true"])',
            'input[type="text"]:not([aria-hidden="true"])',
            'input[type="search"]:not([aria-hidden="true"])',
            'input:not([type]):not([aria-hidden="true"])',
            '[contenteditable="true"]:not([aria-hidden="true"])'
        ],

        // ---- 发送按钮选择器 ----
        sendButtonSelectors: [
            'div.ds-button--circle[role="button"]',
            '[data-testid="send-button"]',
            'button[aria-label*="send" i]',
            'button[aria-label*="发送" i]',
            'button[type="submit"]',
            '.send-button',
            '.submit-button',
            '.chat-send',
            '.message-send',
            '.composer button[type="submit"]'
        ],

        // ---- 按钮搜索容器（在输入框附近查找） ----
        buttonContainers: '.chat-input-area, .input-area, .composer, .chat-footer, footer, form, [role="form"]',

        // ---- 页面内容提取选择器（优先级从高到低） ----
        // 第1层：AI回复内容
        aiContentSelectors: [
            '.ds-markdown', '[class*="ds-markdown"]',
            '.markdown', '.prose', '.message-content',
            '[data-message-author="assistant"]', '[data-role="assistant"]',
            '.assistant-message', '.ai-message', '.bot-message'
        ],
        // 第2层：对话容器
        chatContentSelectors: [
            '[role="log"]', '.chat-content', '.conversation',
            '.messages', '.message-list', '.chat-messages',
            '.thread', '.dialog', '.chat-body', '.chat-window'
        ],
        // 第3层：通用主内容区
        mainContentSelectors: [
            'main', '[role="main"]', '.main', '.content',
            'article', 'section'
        ],
        // body 兜底过滤文本
        bodyFilterPatterns: /首页|登录|注册|设置|帮助|关于|版权|隐私|条款/g,

        // ---- 内容长度阈值 ----
        pageTextFallbackLength: 1000,   // 未找到输入框时返回的页面文本长度
        aiContentMinLength: 10,         // AI回复最少字符数
        chatContentMinLength: 50,       // 对话容器最少字符数
        maxContentLength: 5000,         // 返回内容最大长度

        // ---- 页面等待策略 ----
        maxPageWaitMs: 120000,          // 发送后最长等待时间
        noButtonSleepMs: 2000,          // 未找到按钮时固定等待
        debounceMs: 2000,               // DOM稳定判断：停止变化多久算完成
        minWaitMs: 3000,                // 最短等待时间
        contentCheckDelay: 2000,        // 内容不完整时重试间隔

        // ---- 内容完整性判断 ----
        completeMinLength: 80,          // 回复最少字符数才算完整
        thinkingPatterns: /用户需要|全面获取信息|分开搜索|搜索.*获取/,

        // ---- 心跳与重连 ----
        heartbeatMs: 30000,             // 心跳间隔
        reconnectDelayMs: 5000          // 断开后重连间隔
    };

    // ========================================================================
    //  运行时状态
    // ========================================================================
    let ws = null;
    let isConnected = false;
    let reconnectTimer = null;

    // ========================================================================
    //  配置加载
    // ========================================================================
    function loadMonitoredUrls() {
        var saved = GM_getValue('monkey_urls', '');
        if (saved) {
            try { return JSON.parse(saved); } catch (e) {}
        }
        return [];
    }

    function isUrlAllowed(url) {
        if (CONFIG.monitoredUrls.length === 0) return true;
        return CONFIG.monitoredUrls.some(function(pattern) {
            return url.indexOf(pattern) === 0;
        });
    }

    // ---- 右键菜单 ----
    GM_registerMenuCommand('🐒 设置监听网址', function() {
        var current = CONFIG.monitoredUrls.join(', ');
        var input = prompt('监听网址前缀（逗号分隔，空=监听所有）:\n当前: ' + (current || '监听所有'), current);
        if (input !== null) {
            var urls = input.split(',').map(function(s) { return s.trim(); }).filter(Boolean);
            GM_setValue('monkey_urls', JSON.stringify(urls));
            alert('已保存，刷新页面生效');
        }
    });

    GM_registerMenuCommand('🐒 查看当前监听', function() {
        if (CONFIG.monitoredUrls.length === 0) {
            alert('当前监听所有网址');
        } else {
            alert('当前监听:\n' + CONFIG.monitoredUrls.join('\n'));
        }
    });

    // ========================================================================
    //  连接
    // ========================================================================
    window.addEventListener('load', function() {
        if (!isUrlAllowed(window.location.href)) {
            console.log('⏭ Monkey: 网址不在监听列表，跳过:', window.location.href);
            return;
        }
        console.log('🐒 Monkey Proxy Client v2.2 启动');
        connect();
    });

    function connect() {
        ws = new WebSocket(CONFIG.wsUrl);

        ws.onopen = function() {
            isConnected = true;
            console.log('✅ 已连接到PC代理');
            ws.send(JSON.stringify({
                type: 'register',
                role: 'browser',
                description: document.title + ' - ' + window.location.href,
                metadata: {
                    url: window.location.href,
                    title: document.title
                }
            }));
        };

        ws.onmessage = async function(event) {
            try {
                var data = JSON.parse(event.data);
                if (data.type === 'register_success') {
                    console.log('✅ 注册成功:', data.conn_id);
                } else if (data.type === 'req') {
                    console.log('📨 收到请求:', data);
                    var result = await executeInjectLogic(data.data);
                    ws.send(JSON.stringify({
                        id: data.id,
                        type: 'res',
                        target: data.target,
                        data: result
                    }));
                }
            } catch (error) {
                console.error('❌ 处理消息失败:', error);
            }
        };

        ws.onclose = function() {
            isConnected = false;
            console.log('❌ 连接断开，' + (CONFIG.reconnectDelayMs / 1000) + '秒后重连...');
            scheduleReconnect();
        };

        ws.onerror = function(error) {
            console.error('WebSocket错误:', error);
        };
    }

    function scheduleReconnect() {
        if (reconnectTimer) clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(connect, CONFIG.reconnectDelayMs);
    }

    // ========================================================================
    //  核心注入逻辑
    // ========================================================================
    async function executeInjectLogic(text) {
        try {
            var input = findInputBox();
            if (!input) {
                return {
                    success: false,
                    message: "未找到可填写的输入框",
                    data: {
                        url: window.location.href,
                        title: document.title,
                        pageText: document.body.innerText.substring(0, CONFIG.pageTextFallbackLength)
                    }
                };
            }

            injectText(input, text);

            var sendButton = findSendButton();
            var buttonClicked = false;
            if (sendButton) {
                sendButton.click();
                buttonClicked = true;
            }

            if (buttonClicked) {
                await waitForPageUpdate(CONFIG.maxPageWaitMs);
            } else {
                await sleep(CONFIG.noButtonSleepMs);
            }

            var updatedContent = getPageContent();

            return {
                success: true,
                message: buttonClicked ? "已发送消息并获取更新" : "已填写输入框（未找到发送按钮）",
                data: {
                    url: window.location.href,
                    title: document.title,
                    inputText: input.value || input.textContent || input.innerText,
                    buttonClicked: buttonClicked,
                    updatedContent: updatedContent
                }
            };
        } catch (error) {
            return {
                success: false,
                message: '执行失败: ' + error.message,
                data: { error: error.stack }
            };
        }
    }

    // ========================================================================
    //  输入框查找
    // ========================================================================
    function findInputBox() {
        var selectors = CONFIG.inputSelectors;
        for (var i = 0; i < selectors.length; i++) {
            try {
                var elements = document.querySelectorAll(selectors[i]);
                for (var j = 0; j < elements.length; j++) {
                    if (elements[j].offsetParent !== null) {
                        return elements[j];
                    }
                }
            } catch (e) {}
        }

        var allInputs = document.querySelectorAll('input:not([type="hidden"]), textarea, [contenteditable]');
        var maxSize = 0;
        var bestInput = null;
        allInputs.forEach(function(el) {
            var rect = el.getBoundingClientRect();
            var size = rect.width * rect.height;
            if (size > maxSize && el.offsetParent !== null) {
                maxSize = size;
                bestInput = el;
            }
        });
        return bestInput;
    }

    // ========================================================================
    //  文本注入（React/Vue 兼容）
    // ========================================================================
    function injectText(element, text) {
        element.focus();

        if (element.isContentEditable) {
            element.textContent = text;
            element.dispatchEvent(new Event('input', { bubbles: true }));
            element.dispatchEvent(new Event('change', { bubbles: true }));
            return;
        }

        try {
            var proto = element.tagName === 'TEXTAREA'
                ? window.HTMLTextAreaElement.prototype
                : window.HTMLInputElement.prototype;
            var nativeSetter = Object.getOwnPropertyDescriptor(proto, 'value').set;
            nativeSetter.call(element, text);
        } catch (e) {
            element.value = text;
        }

        element.dispatchEvent(new Event('input', { bubbles: true }));
        element.dispatchEvent(new Event('change', { bubbles: true }));
        element.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true }));
        element.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
    }

    // ========================================================================
    //  发送按钮查找
    // ========================================================================
    function findSendButton() {
        var input = findInputBox();
        var selectors = CONFIG.sendButtonSelectors;

        // 优先：输入框附近查找
        if (input) {
            var containers = [
                input.parentElement,
                input.closest(CONFIG.buttonContainers)
            ];
            for (var ci = 0; ci < containers.length; ci++) {
                var container = containers[ci];
                if (!container) continue;
                for (var si = 0; si < selectors.length; si++) {
                    try {
                        var el = container.querySelector(selectors[si]);
                        if (el && el.offsetParent !== null) return el;
                    } catch (e) {}
                }
            }
        }

        // 全局兜底
        for (var i = 0; i < selectors.length; i++) {
            try {
                var elements = document.querySelectorAll(selectors[i]);
                for (var j = 0; j < elements.length; j++) {
                    if (elements[j].offsetParent !== null) return elements[j];
                }
            } catch (e) {}
        }

        return null;
    }

    // ========================================================================
    //  页面内容获取
    // ========================================================================
    function getPageContent() {
        // 第1层：AI回复内容
        return trySelectors(CONFIG.aiContentSelectors, CONFIG.aiContentMinLength, true)
            // 第2层：对话容器
            || trySelectors(CONFIG.chatContentSelectors, CONFIG.chatContentMinLength, true)
            // 第3层：通用主内容区
            || trySelectors(CONFIG.mainContentSelectors, CONFIG.chatContentMinLength, false)
            // 兜底：body
            || fallbackContent();
    }

    function trySelectors(selectors, minLength, takeLast) {
        for (var i = 0; i < selectors.length; i++) {
            try {
                var els = document.querySelectorAll(selectors[i]);
                if (els.length === 0) continue;
                if (takeLast) {
                    for (var j = els.length - 1; j >= 0; j--) {
                        var text = els[j].innerText.trim();
                        if (text.length > minLength) return text.substring(0, CONFIG.maxContentLength);
                    }
                } else {
                    var el = els[0];
                    if (el && el.textContent.trim().length > minLength) {
                        return el.innerText.substring(0, CONFIG.maxContentLength);
                    }
                }
            } catch (e) {}
        }
        return null;
    }

    function fallbackContent() {
        var filtered = document.body.innerText
            .replace(CONFIG.bodyFilterPatterns, '')
            .replace(/\s+/g, ' ')
            .trim();
        return filtered.substring(0, CONFIG.maxContentLength);
    }

    // ========================================================================
    //  智能页面等待（MutationObserver + 内容完整性检测）
    // ========================================================================
    function waitForPageUpdate(maxWaitMs) {
        return new Promise(function(resolve) {
            var startTime = Date.now();
            var debounceTimer = null;
            var resolved = false;

            function isContentComplete() {
                var els = document.querySelectorAll('.ds-markdown, [class*="ds-markdown"], .markdown, .prose, [data-message-author="assistant"]');
                for (var i = 0; i < els.length; i++) {
                    var text = els[i].innerText.trim();
                    if (text.length > CONFIG.completeMinLength && !CONFIG.thinkingPatterns.test(text)) {
                        return true;
                    }
                }
                return false;
            }

            function finish() {
                if (resolved) return;
                if (Date.now() - startTime < CONFIG.minWaitMs) return;

                if (!isContentComplete()) {
                    debounceTimer = setTimeout(finish, CONFIG.contentCheckDelay);
                    return;
                }

                resolved = true;
                observer.disconnect();
                clearTimeout(maxTimer);
                resolve();
            }

            var maxTimer = setTimeout(function() {
                if (!resolved) {
                    resolved = true;
                    observer.disconnect();
                    resolve();
                }
            }, maxWaitMs);

            var observer = new MutationObserver(function() {
                if (debounceTimer) clearTimeout(debounceTimer);
                debounceTimer = setTimeout(finish, CONFIG.debounceMs);
            });

            observer.observe(document.documentElement || document.body, {
                childList: true,
                subtree: true,
                characterData: true,
                attributes: true
            });
        });
    }

    // ========================================================================
    //  辅助
    // ========================================================================
    function sleep(ms) {
        return new Promise(function(resolve) { setTimeout(resolve, ms); });
    }

    // ========================================================================
    //  清理与心跳
    // ========================================================================
    window.addEventListener('beforeunload', function() {
        if (reconnectTimer) clearTimeout(reconnectTimer);
        if (ws) ws.close();
    });

    setInterval(function() {
        if (isConnected && ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'ping' }));
        }
    }, CONFIG.heartbeatMs);

})();
