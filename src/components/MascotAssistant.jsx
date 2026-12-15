import React, { useState, useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { useLang } from '../context/LanguageContext';
import { API_BASE } from '../config';
import { getTranslatedField } from '../utils/langUtils';
import { MessageCircle, X } from 'lucide-react';
import ChibiMascot from './ChibiMascot';
import './MascotAssistant.css';

const DRAG_PHRASES = {
    en: ["Whoa, I'm dizzy! (＠_＠;)", "Where are you taking me? 🚀", "Put me down gently! 💦", "Wheee! ✨"],
    zh: ["呜哇，好晕啊！(＠_＠;)", "你要把我带去哪？🚀", "轻、轻点放我下来！💦", "起飞咯~~ ✨٩(◕‿◕｡)۶"],
    ja: ["うわっ、目が回る！(＠_＠;)", "どこに連れて行くの？🚀", "優しく下ろしてね！💦", "わーい！✨"],
    ko: ["우와, 어지러워! (＠_＠;)", "어디로 데려가는 거야? 🚀", "살살 내려줘! 💦", "야호! ✨"]
};

const REGULAR_PHRASES = {
    en: [
        "Hi there! Need help finding some good anime? 🌸",
        "Don't forget to check out our Trending section! 🔥",
        "Did you know? Anime is awesome! (ﾉ◕ヮ◕)ﾉ*:･ﾟ✧",
        "Click me anytime if you're bored! 🖱️✨",
        "Welcome to AnimePulse! Enjoy your stay~ 🍵"
    ],
    en_affinity_mid: [
        "You've been clicking me a lot! I like it~ 💕",
        "I'm so glad you're here today! 🌸",
        "Watching anime with you is the best! ✨"
    ],
    en_affinity_high: [
        "Master! What are we watching next? 💖",
        "I will always be by your side! ( ˘ ³˘)♥",
        "You're my favorite person in the whole world! 🌟"
    ],
    zh: [
        "你好呀！今天想看点什么番呢？🌸(≧◡≦)",
        "别忘了看看我们的热门排行哦！🔥",
        "宅在家里看动漫最舒服啦~ 🍿( ˘ ³˘)♥",
        "无聊的话随时点我哦！✨",
        "欢迎来到 AnimePulse！祝你逛得开心~ 🍵"
    ],
    zh_affinity_mid: [
        "今天也很努力在看番呢！我一直陪着你哦~ 💕",
        "一直戳我，是不是喜欢上我啦？🌸",
        "有你陪着，每天都很有趣呢！✨"
    ],
    zh_affinity_high: [
        "主人，今天也要看个痛快哦！( ˘ ³˘)♥ 💖",
        "我会一直一直陪伴在你身边的！🌟",
        "最喜欢看你阅读新闻时专注的样子了！💕"
    ],
    ja: [
        "こんにちは！どのアニメを見たいですか？🌸",
        "トレンドセクションもチェックしてね！🔥",
        "アニメって最高だよね！(ﾉ◕ヮ◕)ﾉ*:･ﾟ✧",
        "退屈ならいつでも私をクリックしてね！🖱️✨",
        "AnimePulseへようこそ！ゆっくりしていってね～🍵"
    ],
    ja_affinity_mid: [
        "今日も一緒にアニメ見ようね！💕",
        "いっぱいクリックしてくれて嬉しいな〜🌸",
        "あなたと過ごす時間が一番好き！✨"
    ],
    ja_affinity_high: [
        "ご主人様！次は何を見るの？💖",
        "ずっとずっとそばにいるよ！( ˘ ³˘)♥",
        "世界中であなたが一番大好き！🌟"
    ],
    ko: [
        "안녕하세요! 어떤 애니메이션을 찾으시나요? 🌸",
        "인기 게시물을 확인하는 것을 잊지 마세요! 🔥",
        "애니메이션은 정말 멋져요! (ﾉ◕ヮ◕) 객",
        "심심하면 언제든지 저를 클릭하세요! 🖱️✨",
        "AnimePulse에 오신 것을 환영합니다! 즐거운 시간 보내세요~ 🍵"
    ],
    ko_affinity_mid: [
        "오늘도 애니메이션 보러 왔구나! 반가워~ 💕",
        "계속 클릭하니까 기분 좋은걸? 🌸",
        "너랑 같이 있는 시간이 제일 좋아! ✨"
    ],
    ko_affinity_high: [
        "주인님! 다음은 뭘 볼까요? 💖",
        "항상 당신 곁에 있을게요! ( ˘ ³˘)♥",
        "이 세상에서 당신이 제일 좋아요! 🌟"
    ]
};

export default function MascotAssistant() {
    const { lang } = useLang();
    const location = useLocation();
    
    const [isOpen, setIsOpen] = useState(false);
    const [currentPhrase, setCurrentPhrase] = useState("");
    
    // Feature States
    const [isHidden, setIsHidden] = useState(false);
    const [affinity, setAffinity] = useState(0);

    // Drag state
    const [position, setPosition] = useState({ left: 32, top: window.innerHeight - 380 });
    const [isDragging, setIsDragging] = useState(false);
    const [clickTrigger, setClickTrigger] = useState(0);
    
    const dragRef = useRef({
        startX: 0,
        startY: 0,
        startLeft: 0,
        startTop: 0,
        didDrag: false
    });
    const timerRef = useRef(null);
    
    const [isHovered, setIsHovered] = useState(false);
    const [clickExpression, setClickExpression] = useState(null);
    const [isPouting, setIsPouting] = useState(false);
    const [isSleeping, setIsSleeping] = useState(false);

    // Chat States
    const [isChatMode, setIsChatMode] = useState(false);
    const [chatHistory, setChatHistory] = useState([
        { role: 'assistant', content: lang === 'zh' ? '我是你的专属动漫助手，有什么可以帮你的吗？' : 'I am your personal anime assistant! How can I help you?' }
    ]);
    const [chatInput, setChatInput] = useState('');
    const [isTyping, setIsTyping] = useState(false);
    const chatEndRef = useRef(null);

    const clickCountRef = useRef(0);
    const clickTimerRef = useRef(null);
    const poutTimerRef = useRef(null);

    // Sleep timer (15s inactivity)
    useEffect(() => {
        let sleepTimer;
        const resetSleep = () => {
            setIsSleeping(false);
            clearTimeout(sleepTimer);
            sleepTimer = setTimeout(() => setIsSleeping(true), 15000);
        };
        window.addEventListener('mousemove', resetSleep);
        window.addEventListener('keydown', resetSleep);
        resetSleep();
        return () => {
            window.removeEventListener('mousemove', resetSleep);
            window.removeEventListener('keydown', resetSleep);
            clearTimeout(sleepTimer);
        };
    }, []);

    // Initial positioning and state loading on mount
    useEffect(() => {
        const savedPos = localStorage.getItem('mascot_position');
        if (savedPos) {
            try {
                const { left, top } = JSON.parse(savedPos);
                setPosition({
                    left: Math.max(0, Math.min(left, window.innerWidth - 250)),
                    top: Math.max(0, Math.min(top, window.innerHeight - 350))
                });
            } catch(e) {}
        } else {
            setPosition({ left: 32, top: window.innerHeight - 380 });
        }
        
        const savedHidden = localStorage.getItem('mascot_hidden');
        if (savedHidden === 'true') {
            setIsHidden(true);
        }

        const savedAffinity = localStorage.getItem('mascot_affinity');
        if (savedAffinity) {
            setAffinity(parseInt(savedAffinity, 10));
        }
    }, []);

    // Time-based regular greetings
    const getRegularGreeting = async () => {
        // 5% chance for Easter Egg
        if (Math.random() < 0.05) {
            try {
                const res = await fetch(`${API_BASE}/api/easter-egg`);
                const data = await res.json();
                if (data.success && data.easter_egg) {
                    const article = data.easter_egg;
                    return (
                        <div className="mascot-recommend-bubble" style={{ border: '2px dashed #f59e0b', padding: '5px' }}>
                            <p style={{ color: '#d97706', fontWeight: 'bold' }}>
                                {lang === 'zh' ? '✨ 我闻到了宝藏的味道！' : '✨ I found a hidden treasure!'}
                            </p>
                            <button 
                                className="mascot-link-btn" 
                                style={{ background: 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' }}
                                onClick={() => { window.location.href = `/${lang}/post/${article.slug}` }}
                            >
                                {article.title}
                            </button>
                        </div>
                    );
                }
            } catch (e) {}
        }

        const hour = new Date().getHours();
        const isNight = hour >= 22 || hour <= 4;
        const isMorning = hour >= 5 && hour <= 11;
        const isAfternoon = hour >= 12 && hour <= 17;

        // 30% chance to recommend a trending article instead of generic greeting
        if (Math.random() < 0.3) {
            try {
                const res = await fetch(`${API_BASE}/api/trending`);
                const data = await res.json();
                if (data.success && data.trending.length > 0) {
                    const article = data.trending[Math.floor(Math.random() * data.trending.length)];
                    return (
                        <div className="mascot-recommend-bubble">
                            <p>{lang === 'zh' ? '不知道看什么？猜你喜欢：' : 'Looking for something? Try this:'}</p>
                            <button className="mascot-link-btn" onClick={() => { window.location.href = `/${lang}/post/${article.slug}` }}>
                                {getTranslatedField(article, lang, 'title')}
                            </button>
                        </div>
                    );
                }
            } catch (e) {}
        }

        if (Math.random() < 0.4) {
            if (lang === 'zh') {
                if (isNight) return ["这么晚了还在看动漫吗？记得早点睡哦 🌙", "夜猫子你好！身体最重要哦~ ☕"][Math.floor(Math.random()*2)];
                if (isMorning) return ["早上好！开启元气满满的一天！☀️(๑•̀ㅂ•́)و✧", "早呀，今天追什么新番？🍞"][Math.floor(Math.random()*2)];
                if (isAfternoon) return ["下午好呀，喝杯下午茶看点动漫吧！🍰", "有点困了吗？我陪你！💪"][Math.floor(Math.random()*2)];
            } else if (lang === 'ja') {
                if (isNight) return "こんなに遅くまでアニメ見てるの？🌙";
                if (isMorning) return "おはよう！今日も一日頑張ろう！☀️";
            } else if (lang === 'ko') {
                if (isNight) return "이렇게 늦게까지 애니메이션을 보시나요? 🌙";
            } else {
                if (isNight) return "Still up watching anime this late? 🌙";
                if (isMorning) return "Good morning! Ready for some anime? ☀️";
            }
        }

        // Use affinity tier
        let listKey = lang;
        if (!REGULAR_PHRASES[lang]) listKey = 'en';

        if (affinity > 100 && Math.random() < 0.6) {
            listKey += '_affinity_high';
        } else if (affinity > 20 && Math.random() < 0.5) {
            listKey += '_affinity_mid';
        }

        const langPhrases = REGULAR_PHRASES[listKey] || REGULAR_PHRASES[lang] || REGULAR_PHRASES['en'];
        return langPhrases[Math.floor(Math.random() * langPhrases.length)];
    };

    const getDragPhrase = () => {
        const phrases = DRAG_PHRASES[lang] || DRAG_PHRASES['en'];
        return phrases[Math.floor(Math.random() * phrases.length)];
    };

    const triggerBubble = async (phraseOrPromise, holdDuration = 4000) => {
        // Prevent random bubbles from overwriting chat mode
        if (isChatMode) return;

        if (timerRef.current) clearTimeout(timerRef.current);
        
        let phrase = phraseOrPromise;
        if (phraseOrPromise instanceof Promise) {
            phrase = await phraseOrPromise;
        }
        
        setCurrentPhrase(phrase);
        setIsOpen(true);
        timerRef.current = setTimeout(() => {
            setIsOpen(false);
        }, holdDuration);
    };

    const handleSendChat = async () => {
        if (!chatInput.trim() || isTyping) return;
        const userMsg = chatInput.trim();
        setChatInput('');
        setChatHistory(prev => [...prev, { role: 'user', content: userMsg }]);
        setIsTyping(true);
        
        try {
            const res = await fetch(`${API_BASE}/api/mascot/chat`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: userMsg, history: chatHistory })
            });
            const data = await res.json();
            
            if (data.reply) {
                setChatHistory(prev => [...prev, { role: 'assistant', content: data.reply }]);
            } else {
                setChatHistory(prev => [...prev, { role: 'system', content: 'Connection error' }]);
            }
        } catch(e) {
            setChatHistory(prev => [...prev, { role: 'system', content: 'Network error' }]);
        } finally {
            setIsTyping(false);
        }
    };

    useEffect(() => {
        if (isChatMode && chatEndRef.current) {
            chatEndRef.current.scrollIntoView({ behavior: 'smooth' });
        }
    }, [chatHistory, isChatMode, isTyping]);

    // Drag Handlers
    const onMouseDown = (e) => {
        const clientX = e.touches ? e.touches[0].clientX : e.clientX;
        const clientY = e.touches ? e.touches[0].clientY : e.clientY;

        dragRef.current = {
            startX: clientX,
            startY: clientY,
            startLeft: position.left,
            startTop: position.top,
            didDrag: false
        };
        setIsDragging(true);
        setIsOpen(false);
    };

    useEffect(() => {
        const onMouseMove = (e) => {
            if (!isDragging) return;
            const clientX = e.touches ? e.touches[0].clientX : e.clientX;
            const clientY = e.touches ? e.touches[0].clientY : e.clientY;

            const dx = clientX - dragRef.current.startX;
            const dy = clientY - dragRef.current.startY;

            if (Math.abs(dx) > 5 || Math.abs(dy) > 5) {
                dragRef.current.didDrag = true;
            }

            let newLeft = dragRef.current.startLeft + dx;
            let newTop = dragRef.current.startTop + dy;

            newLeft = Math.max(0, Math.min(newLeft, window.innerWidth - 250)); 
            newTop = Math.max(0, Math.min(newTop, window.innerHeight - 350));

            setPosition({ left: newLeft, top: newTop });
        };

        const onMouseUp = () => {
            if (!isDragging) return;
            setIsDragging(false);

            if (dragRef.current.didDrag) {
                triggerBubble(getDragPhrase());
                localStorage.setItem('mascot_position', JSON.stringify(position));
            } else {
                // Increase affinity on click
                setAffinity(prev => {
                    const newAff = prev + 1;
                    localStorage.setItem('mascot_affinity', newAff);
                    return newAff;
                });

                // Handle clicks (Surprised / Pouting / Happy)
                clickCountRef.current += 1;
                setTimeout(() => { clickCountRef.current = Math.max(0, clickCountRef.current - 1); }, 3000);
                
                if (clickCountRef.current >= 4) {
                    setIsPouting(true);
                    clearTimeout(poutTimerRef.current);
                    poutTimerRef.current = setTimeout(() => setIsPouting(false), 3000);
                } else {
                    const reactions = ['surprised', 'happy', 'thinking', 'heart', 'peace'];
                    // High affinity makes heart more common
                    if (affinity > 100) reactions.push('heart', 'heart', 'heart');
                    
                    const reaction = reactions[Math.floor(Math.random() * reactions.length)];
                    setClickExpression(reaction);
                    clearTimeout(clickTimerRef.current);
                    clickTimerRef.current = setTimeout(() => setClickExpression(null), 1500);
                }

                // Trigger random phrase instead of opening chat immediately
                triggerBubble(getRegularGreeting());
                setClickTrigger(Date.now());
            }
        };

        if (isDragging) {
            window.addEventListener('mousemove', onMouseMove, { passive: false });
            window.addEventListener('touchmove', onMouseMove, { passive: false });
            window.addEventListener('mouseup', onMouseUp);
            window.addEventListener('touchend', onMouseUp);
        }

        return () => {
            window.removeEventListener('mousemove', onMouseMove);
            window.removeEventListener('touchmove', onMouseMove);
            window.removeEventListener('mouseup', onMouseUp);
            window.removeEventListener('touchend', onMouseUp);
        };
    }, [isDragging, position, lang]);

    // Route Awareness
    useEffect(() => {
        const routeMsgs = {
            post: {
                zh: '哇，这篇文章看起来很有趣！看完记得在下面留言哦~ 💖',
                en: 'Wow, this article looks interesting! Don\'t forget to comment~ 💖',
                ja: 'わぁ、この記事面白そう！読んだらコメント残してね〜 💖',
                ko: '와, 이 기사 재밌어 보여요! 다 읽고 댓글 남겨주세요~ 💖'
            },
            anime: {
                zh: '在找好看的番剧吗？让我来帮你找找看！👀',
                en: 'Looking for some good anime? Let me help! 👀',
                ja: '面白いアニメを探してるの？手伝うよ！👀',
                ko: '재미있는 애니메이션을 찾으시나요? 제가 도와드릴게요! 👀'
            },
            rankings: {
                zh: '排行榜上的神作你都看过了吗？🏆',
                en: 'Have you watched all the masterpieces on the ranking? 🏆',
                ja: 'ランキングの名作は全部見た？🏆',
                ko: '랭킹의 명작들은 다 보셨나요? 🏆'
            },
            home: {
                zh: '欢迎回来 AnimePulse！今天看点什么好呢？',
                en: 'Welcome back! What are we watching today?',
                ja: 'おかえりなさい！今日は何を見る？',
                ko: '돌아오신 것을 환영합니다! 오늘은 뭘 볼까요?'
            }
        };

        if (location.pathname.includes('/post/')) {
            triggerBubble(routeMsgs.post[lang] || routeMsgs.post.en, 5000);
        } else if (location.pathname.includes('/anime')) {
            triggerBubble(routeMsgs.anime[lang] || routeMsgs.anime.en, 5000);
        } else if (location.pathname.includes('/rankings')) {
            triggerBubble(routeMsgs.rankings[lang] || routeMsgs.rankings.en, 5000);
        } else if (location.pathname === `/${lang}` || location.pathname === '/') {
            // Wait a little before greeting on home
            setTimeout(() => {
                triggerBubble(routeMsgs.home[lang] || routeMsgs.home.en, 4000);
            }, 1000);
        }
    }, [location.pathname, lang]);

    // Scroll tracking for reading progress
    useEffect(() => {
        let hasCheered = false;
        
        const handleScroll = () => {
            if (!location.pathname.includes('/post/') || hasCheered) return;
            
            const scrolled = window.scrollY;
            const scrollable = document.documentElement.scrollHeight - window.innerHeight;
            
            if (scrollable > 500 && (scrolled / scrollable) > 0.7) {
                hasCheered = true; // only cheer once per page load
                
                const cheerMsgs = {
                    zh: '你阅读得好认真呀！快看完了，加油！ (ง •̀_•́)ง',
                    en: 'You are reading so carefully! Almost done, keep going! (ง •̀_•́)ง',
                    ja: '真剣に読んでるね！もう少しだよ、頑張って！ (ง •̀_•́)ง',
                    ko: '정말 집중해서 읽으시네요! 거의 다 읽었어요, 파이팅! (ง •̀_•́)ง'
                };

                triggerBubble(
                    <div className="mascot-recommend-bubble">
                        <p>{cheerMsgs[lang] || cheerMsgs.en}</p>
                    </div>, 
                    5000
                );
                // Make her happy briefly
                setClickTrigger(Date.now());
            }
        };

        window.addEventListener('scroll', handleScroll, { passive: true });
        return () => window.removeEventListener('scroll', handleScroll);
    }, [location.pathname, lang]);

    useEffect(() => {
        return () => {
            if (timerRef.current) clearTimeout(timerRef.current);
        };
    }, []);

    let expressionState = 'idle';
    if (isDragging) {
        expressionState = 'happy';
    } else if (isPouting) {
        expressionState = 'pouting';
    } else if (clickExpression) {
        expressionState = clickExpression;
    } else if (isOpen) {
        expressionState = 'happy';
    } else if (isHovered) {
        expressionState = 'thinking';
    } else if (isSleeping) {
        expressionState = 'sleeping';
    }

    const handleDoubleClick = () => {
        window.scrollTo({ top: 0, behavior: 'smooth' });
        const cheerMsgs = {
            zh: '起飞咯！🚀',
            en: 'Wheee! 🚀',
            ja: '飛ぶよ！🚀',
            ko: '날아갑니다! 🚀'
        };
        triggerBubble(cheerMsgs[lang] || cheerMsgs.en, 3000);
        setClickExpression('happy');
        clearTimeout(clickTimerRef.current);
        clickTimerRef.current = setTimeout(() => setClickExpression(null), 3000);
    };

    const handleSummon = () => {
        setIsHidden(false);
        localStorage.removeItem('mascot_hidden');
        const welcomeBackMsgs = {
            zh: '我回来啦！需要帮忙吗？✨',
            en: 'I\'m back! Need help? ✨',
            ja: 'ただいま！手伝おうか？✨',
            ko: '돌아왔어요! 도와드릴까요? ✨'
        };
        triggerBubble(welcomeBackMsgs[lang] || welcomeBackMsgs.en, 4000);
        setClickTrigger(Date.now()); // Trigger enter animation
    };

    const openChat = () => {
        setIsChatMode(true);
        setIsOpen(true);
        if (timerRef.current) clearTimeout(timerRef.current);
    };

    const closeChat = (e) => {
        if (e) e.stopPropagation();
        setIsChatMode(false);
        setIsOpen(false);
    };



    return (
        <>
            <div 
                className={`mascot-container ${isDragging ? 'dragging' : ''} ${isHidden ? 'hidden' : ''}`}
                style={{ left: `${position.left}px`, top: `${position.top}px` }}
            >
                <div className={`mascot-bubble ${isOpen && !isHidden ? 'show' : ''}`}>
                    {isChatMode ? (
                        <div className="mascot-chat-container" onClick={(e) => e.stopPropagation()} onMouseDown={(e) => e.stopPropagation()}>
                            <div className="mascot-chat-header">
                                <span>{lang === 'zh' ? 'AI 伴游助理' : 'AI Assistant'}</span>
                                <button className="mascot-chat-close" onClick={closeChat}>×</button>
                            </div>
                            <div className="mascot-chat-history">
                                {chatHistory.length === 0 && (
                                    <div className="mascot-chat-msg system">
                                        {lang === 'zh' ? '今天想聊点什么呢？' : 'What do you want to talk about today?'}
                                    </div>
                                )}
                                {chatHistory.map((msg, idx) => (
                                    <div key={idx} className={`mascot-chat-msg ${msg.role}`}>
                                        {msg.content}
                                    </div>
                                ))}
                                {isTyping && <div className="mascot-typing-indicator">Typing...</div>}
                                <div ref={chatEndRef} />
                            </div>
                            <div className="mascot-chat-input-area">
                                <input 
                                    type="text" 
                                    className="mascot-chat-input"
                                    value={chatInput}
                                    onChange={e => setChatInput(e.target.value)}
                                    onKeyDown={e => {
                                        if (e.key === 'Enter' && !isTyping && chatInput.trim()) {
                                            handleSendChat();
                                        }
                                    }}
                                    placeholder={lang === 'zh' ? '说点什么... (100字以内)' : 'Say something... (max 100)'}
                                    maxLength={100}
                                />
                                <button 
                                    className="mascot-chat-send"
                                    onClick={handleSendChat}
                                    disabled={isTyping || !chatInput.trim()}
                                >
                                    ➤
                                </button>
                            </div>
                        </div>
                    ) : (
                        currentPhrase
                    )}
                </div>
                
                <div 
                    className="mascot-avatar-wrapper" 
                    onMouseDown={onMouseDown}
                    onTouchStart={onMouseDown}
                    onMouseEnter={() => setIsHovered(true)}
                    onMouseLeave={() => setIsHovered(false)}
                    onDoubleClick={handleDoubleClick}
                    title={lang === 'zh' ? '拖拽我或者点击我！双击可以回到顶部哦' : 'Drag or click me! Double click to go to top'}
                >
                    <div className="mascot-controls">
                        <button className="mascot-control-btn" onClick={(e) => { e.stopPropagation(); openChat(); }} title="与我聊天">
                            <MessageCircle size={18} />
                            <span>聊天</span>
                        </button>
                        <button className="mascot-control-btn" onClick={(e) => { e.stopPropagation(); setIsHidden(true); localStorage.setItem('mascot_hidden', 'true'); }} title="隐藏助手">
                            <X size={18} />
                            <span>隐藏</span>
                        </button>
                    </div>
                    <ChibiMascot isDragging={isDragging} clickTrigger={clickTrigger} expressionState={expressionState} />
                </div>
            </div>

            <div 
                className={`mascot-summon-badge ${isHidden ? 'show' : ''}`}
                onClick={handleSummon}
                title={lang === 'zh' ? '召唤页面宠物' : 'Summon Mascot'}
            >
                🐾
            </div>
        </>
    );
}
