import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import os
import math
import re
import json
import ctypes
from collections import Counter

# --- СТОП-СЛОВА ---
STOP_WORDS = {
    "и", "в", "во", "не", "на", "я", "быть", "он", "с", "что", "а", "по", "это", "она", "этот", "к", "но", "они", "мы", "как", "из", "у", "который", "то", "за", "свой", "что", "весь", "год", "от", "так", "о", "для", "ты", "же", "все", "тот", "мочь", "вы", "человек", "такой", "его", "сказать", "только", "или", "еще", "бы", "себя", "один", "как", "уже", "до", "время", "если", "сам", "когда", "другой", "вот", "говорить", "наш", "мой", "там", "стал", "при", "где", "нет", "под", "ну", "какой", "дело", "хоть", "ни", "теперь", "ли", "чем", "после", "над", "кто", "да", "даже", "тут", "потому", "чего", "лишь", "свое", "своя", "свои", "себе"
}

# --- КОНФИГ ---
class ConfigManager:
    CONFIG_FILE = "config.json"
    
    DEFAULT_THEMES = {
        "Dark": {
            "bg_main": "#2b2b2b", "fg_main": "#e0e0e0",
            "bg_entry": "#404040", "fg_entry": "#ffffff",
            "bg_text": "#1e1e1e", "fg_text": "#d4d4d4",
            "btn_bg": "#505050", "btn_fg": "#aaaaaa",
            "btn_fg_active": "#ffffff",
            "select_bg": "#2a5d8f", 
            "highlight": "#3a3a3a",
            "sidebar_bg": "#252525",
            "scrollbar": "#404040",
            "scroll_thumb": "#606060",
            "scroll_active": "#808080"
        },
        "Sepia": {
            "bg_main": "#f4ecd8", "fg_main": "#5b4636",
            "bg_entry": "#e8dec0", "fg_entry": "#3e2f24",
            "bg_text": "#fdf6e3", "fg_text": "#3e2f24",
            "btn_bg": "#dcc8a0", "btn_fg": "#8b7666",
            "btn_fg_active": "#3e2f24",
            "select_bg": "#c19e68",
            "highlight": "#e4d6b6",
            "sidebar_bg": "#efe0c5",
            "scrollbar": "#f4ecd8",
            "scroll_thumb": "#dcc8a0",
            "scroll_active": "#cbb080"
        },
        "Light": {
            "bg_main": "#f0f0f0", "fg_main": "#000000",
            "bg_entry": "#ffffff", "fg_entry": "#000000",
            "bg_text": "#ffffff", "fg_text": "#000000",
            "btn_bg": "#e1e1e1", "btn_fg": "#777777",
            "btn_fg_active": "#000000",
            "select_bg": "#4a90e2", 
            "highlight": "#dcdcdc",
            "sidebar_bg": "#e8e8e8",
            "scrollbar": "#f0f0f0",
            "scroll_thumb": "#cdcdcd",
            "scroll_active": "#a6a6a6"
        }
    }

    def __init__(self):
        self.config = {
            "keyword": "глава",
            "current_theme": "Dark",
            "font_family": "Georgia",
            "font_size": 14,
            "bookmarks": {} 
        }
        self.load_config()

    def load_config(self):
        if os.path.exists(self.CONFIG_FILE):
            try:
                with open(self.CONFIG_FILE, 'r', encoding='utf-8') as f:
                    self.config.update(json.load(f))
            except: pass
        else:
            self.save_config()

    def save_config(self):
        try:
            with open(self.CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, indent=4, ensure_ascii=False)
        except: pass

    def get_colors(self):
        return self.DEFAULT_THEMES.get(self.config["current_theme"], self.DEFAULT_THEMES["Dark"])

    def get(self, key):
        return self.config.get(key)

    def set(self, key, value):
        self.config[key] = value
        self.save_config()

    def save_bookmark(self, filepath, chapter_idx, y_pos):
        if "bookmarks" not in self.config: self.config["bookmarks"] = {}
        self.config["bookmarks"][filepath] = {"chapter": chapter_idx, "yview": y_pos}
        self.save_config()

    def get_bookmark(self, filepath):
        return self.config.get("bookmarks", {}).get(filepath, None)


def set_dark_title_bar(window):
    try:
        window.update()
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        set_window_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        get_parent = ctypes.windll.user32.GetParent
        hwnd = get_parent(window.winfo_id())
        value = ctypes.c_int(2)
        set_window_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value), ctypes.sizeof(value))
    except: pass


# --- АНАЛИТИКА V7.1 ---
class AnalyticsWindow:
    def __init__(self, parent, text_data, config_manager):
        self.config_mgr = config_manager
        self.colors = self.config_mgr.get_colors()
        self.text = text_data
        
        self.window = tk.Toplevel(parent)
        self.window.title("Лаборатория текста")
        self.window.geometry("900x700")
        self.window.configure(bg=self.colors['bg_main'])
        
        if self.config_mgr.get("current_theme") == "Dark":
            set_dark_title_bar(self.window)

        # Парсим главы прямо здесь, так как они нужны для аналитики по героям
        self.keyword = self.config_mgr.get("keyword")
        self.chapters = self.parse_chapters_internal()

        self.apply_styles()
        self.setup_ui()

    def parse_chapters_internal(self):
        lines = self.text.splitlines()
        pattern = re.compile(rf"^\s*{re.escape(self.keyword)}\s+[\d\.]+", re.IGNORECASE)
        current_title = "Вступление"
        current_content = []
        found_chapters = []
        for line in lines:
            if pattern.match(line):
                if current_content or current_title != "Вступление":
                    found_chapters.append({'title': current_title, 'content': "\n".join(current_content)})
                current_title = line.strip()
                current_content = [] 
            else:
                current_content.append(line)
        if current_content:
            found_chapters.append({'title': current_title, 'content': "\n".join(current_content)})
        return found_chapters if found_chapters else [{'title': 'Весь текст', 'content': self.text}]

    def apply_styles(self):
        c = self.colors
        style = ttk.Style()
        style.theme_use("clam")
        
        style.configure("Treeview", background=c['bg_text'], foreground=c['fg_text'], fieldbackground=c['bg_text'], borderwidth=0)
        style.configure("Treeview.Heading", background=c['btn_bg'], foreground=c['btn_fg_active'], relief="flat")
        style.map("Treeview", background=[('selected', c['select_bg'])], foreground=[('selected', '#ffffff')])
        
        style.configure("TNotebook", background=c['bg_main'], borderwidth=0)
        style.configure("TNotebook.Tab", background=c['btn_bg'], foreground=c['btn_fg_active'], padding=[15, 8])
        style.map("TNotebook.Tab", background=[('selected', c['select_bg'])], foreground=[('selected', '#ffffff')])

    def setup_ui(self):
        c = self.colors
        notebook = ttk.Notebook(self.window)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)
        
        tabs = [
            ("Общее", self.setup_general_tab),
            ("Слова", self.setup_words_tab),
            ("Предложения", self.setup_sentences_tab),
            ("Повторы", self.setup_repetitions_tab),
            ("Герои", self.setup_characters_tab),
            ("Корректор", self.setup_corrector_tab)
        ]
        
        for name, setup_func in tabs:
            tab = tk.Frame(notebook, bg=c['bg_main'])
            notebook.add(tab, text=f" {name} ")
            setup_func(tab)

    # --- ТАБ 1: ОБЩЕЕ ---
    def setup_general_tab(self, parent):
        c = self.colors
        
        # 1. Диалоги vs Текст
        total_len = len(self.text)
        # Считаем диалоги (строки начинающиеся на тире или в кавычках)
        dialogue_chars = 0
        for line in self.text.splitlines():
            s = line.strip()
            if s.startswith("-") or s.startswith("—") or s.startswith("–"):
                dialogue_chars += len(s)
            # Грубая оценка кавычек «...»
            dialogue_chars += sum(len(m) for m in re.findall(r'«.+?»', s))
            
        dialogue_pct = (dialogue_chars / total_len) * 100 if total_len > 0 else 0
        author_pct = 100 - dialogue_pct
        
        frame_dia = tk.LabelFrame(parent, text="Баланс текста", bg=c['bg_main'], fg=c['fg_main'], padx=10, pady=10)
        frame_dia.pack(fill="x", padx=20, pady=20)
        
        tk.Label(frame_dia, text=f"Авторский текст: {author_pct:.1f}%", bg=c['bg_main'], fg=c['fg_main']).pack(anchor="w")
        tk.Label(frame_dia, text=f"Диалоги: {dialogue_pct:.1f}%", bg=c['bg_main'], fg=c['fg_main']).pack(anchor="w")
        
        # Визуализация бара
        canvas = tk.Canvas(frame_dia, height=30, bg=c['bg_entry'], highlightthickness=0)
        canvas.pack(fill="x", pady=5)
        w = 600 # Условная ширина для расчета, канвас растянется
        canvas.bind("<Configure>", lambda e: self.draw_balance_bar(canvas, author_pct, dialogue_pct, c))

        # 2. Водность
        words = re.findall(r'\w+', self.text.lower())
        total_words = len(words)
        stop_count = sum(1 for w in words if w in STOP_WORDS)
        water_pct = (stop_count / total_words) * 100 if total_words > 0 else 0
        
        frame_water = tk.LabelFrame(parent, text="Качество (Водность)", bg=c['bg_main'], fg=c['fg_main'], padx=10, pady=10)
        frame_water.pack(fill="x", padx=20, pady=10)
        
        tk.Label(frame_water, text=f"Процент стоп-слов: {water_pct:.1f}%", bg=c['bg_main'], fg=c['fg_main'], font=("Arial", 12, "bold")).pack(anchor="w")
        
        advice = "Норма (до 30%)"
        color = "#4caf50" # Green
        if water_pct > 30: 
            advice = "Многовато воды (30-40%)"
            color = "#ff9800" # Orange
        if water_pct > 40: 
            advice = "Текст пересушен или слишком водянист (>40%). Проверь предлоги и местоимения."
            color = "#f44336" # Red
            
        tk.Label(frame_water, text=advice, bg=c['bg_main'], fg=color).pack(anchor="w")

    def draw_balance_bar(self, canvas, p1, p2, c):
        canvas.delete("all")
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        w1 = (p1 / 100) * w
        
        canvas.create_rectangle(0, 0, w1, h, fill=c['btn_bg'], width=0) # Автор
        canvas.create_rectangle(w1, 0, w, h, fill=c['select_bg'], width=0) # Диалоги

    # --- ТАБ 2: СЛОВА ---
    def setup_words_tab(self, parent):
        self.setup_generic_tree(parent, self.calculate_top_words, ["Слово", "Кол-во"], [300, 100])

    def calculate_top_words(self, tree):
        words = re.findall(r'\w+', self.text.lower())
        filtered = [w for w in words if w not in STOP_WORDS and len(w) > 1 and not w.isdigit()]
        for w, count in Counter(filtered).most_common(50):
            tree.insert("", "end", values=(w, count))

    # --- ТАБ 3: ПРЕДЛОЖЕНИЯ (FIXED) ---
    def setup_sentences_tab(self, parent):
        c = self.colors
        
        # Разделение на верхнюю (список) и нижнюю (просмотр) части
        paned = tk.PanedWindow(parent, orient="vertical", bg=c['bg_main'])
        paned.pack(fill="both", expand=True, padx=10, pady=10)
        
        # Верх - Таблица
        frame_top = tk.Frame(paned, bg=c['bg_main'])
        tree = ttk.Treeview(frame_top, columns=("Len", "Chapter", "Preview"), show="headings", height=10)
        tree.heading("Len", text="Слов")
        tree.heading("Chapter", text="Глава")
        tree.heading("Preview", text="Начало предложения")
        tree.column("Len", width=50, anchor="center")
        tree.column("Chapter", width=150, anchor="w")
        tree.column("Preview", width=400, anchor="w")
        
        sb = tk.Scrollbar(frame_top, orient="vertical", command=tree.yview, bg=c['scroll_thumb'], borderwidth=0)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        
        paned.add(frame_top, height=300)

        # Низ - Полный текст
        frame_bot = tk.LabelFrame(paned, text="Полный текст выбранного предложения", bg=c['bg_main'], fg=c['fg_main'])
        txt_view = tk.Text(frame_bot, bg=c['bg_text'], fg=c['fg_text'], wrap="word", height=5, borderwidth=0)
        txt_view.pack(fill="both", expand=True, padx=5, pady=5)
        paned.add(frame_bot)

        # Логика
        all_sentences = []
        for ch in self.chapters:
            # Разбиваем на предложения: .!?
            raw_sents = re.split(r'(?<!\w\.\w.)(?<![A-Z][a-z]\.)(?<=\.|\?|\!)\s', ch['content'])
            for s in raw_sents:
                s = s.strip()
                # Фильтр мусора: длина > 10 символов, есть буквы, не заканчивается на двоеточие (заголовки)
                if len(s) > 15 and re.search(r'[а-яА-Яa-zA-Z]', s) and not s.endswith(":"):
                    word_count = len(s.split())
                    all_sentences.append({
                        "len": word_count,
                        "chapter": ch['title'],
                        "text": s
                    })
        
        # Сортировка по длине
        top_sents = sorted(all_sentences, key=lambda x: x['len'], reverse=True)[:50]
        
        for item in top_sents:
            preview = (item['text'][:60] + "...") if len(item['text']) > 60 else item['text']
            tree.insert("", "end", values=(item['len'], item['chapter'], preview), tags=(item['text'],)) # прячем полный текст в тег

        def on_select(event):
            sel = tree.selection()
            if not sel: return
            # Достаем полный текст из тега (хак, но работает)
            full_text = tree.item(sel[0], "tags")[0]
            txt_view.delete("1.0", "end")
            txt_view.insert("end", full_text)

        tree.bind("<<TreeviewSelect>>", on_select)

    # --- ТАБ 4: ПОВТОРЫ (ТАВТОЛОГИЯ) ---
    def setup_repetitions_tab(self, parent):
        self.setup_generic_tree(parent, self.calculate_repetitions, ["Глава", "Слово", "Контекст"], [150, 100, 400])

    def calculate_repetitions(self, tree):
        # Алгоритм поиска близких повторов
        for ch in self.chapters:
            words = re.findall(r'\w+', ch['content'])
            # Храним (слово, индекс)
            # Приводим к нижнему регистру для сравнения
            clean_words = [(w.lower(), w, i) for i, w in enumerate(words)]
            
            # Проходим окном
            window_size = 40 # Расстояние проверки
            for i in range(len(clean_words)):
                w_lower, w_orig, idx = clean_words[i]
                if w_lower in STOP_WORDS or len(w_lower) < 4: continue
                
                # Смотрим вперед
                for j in range(1, window_size):
                    if i + j >= len(clean_words): break
                    w_next_lower, w_next_orig, idx_next = clean_words[i+j]
                    
                    if w_lower == w_next_lower:
                        # Нашли повтор!
                        # Формируем контекст
                        start = max(0, i - 3)
                        end = min(len(words), i + j + 4)
                        context_list = words[start:end]
                        context_str = " ".join(context_list)
                        # Выделяем капсом повтор для наглядности
                        context_str = context_str.replace(w_orig, f"[{w_orig.upper()}]")
                        
                        tree.insert("", "end", values=(ch['title'], w_orig, context_str))
                        # Прыгаем дальше, чтобы не спамить одной парой
                        break

    # --- ТАБ 5: ГЕРОИ ---
    def setup_characters_tab(self, parent):
        c = self.colors
        
        # Ввод имен
        input_frame = tk.Frame(parent, bg=c['bg_main'], pady=10)
        input_frame.pack(fill="x", padx=10)
        
        tk.Label(input_frame, text="Имена (через запятую):", bg=c['bg_main'], fg=c['fg_main']).pack(side="left")
        entry_names = tk.Entry(input_frame, bg=c['bg_entry'], fg=c['fg_entry'], width=40)
        entry_names.pack(side="left", padx=10)
        entry_names.insert(0, "Химик, Сигнал") # Пример
        
        # Таблица
        tree_frame = tk.Frame(parent, bg=c['bg_main'])
        tree_frame.pack(fill="both", expand=True, padx=10)
        
        # Дерево будет динамическим (колонки зависят от имен)
        self.char_tree = ttk.Treeview(tree_frame, show="headings")
        sb = tk.Scrollbar(tree_frame, orient="vertical", command=self.char_tree.yview, bg=c['scroll_thumb'], borderwidth=0)
        self.char_tree.configure(yscrollcommand=sb.set)
        self.char_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        
        def run_analysis():
            names = [n.strip() for n in entry_names.get().split(",") if n.strip()]
            if not names: return
            
            # Настройка колонок
            cols = ["Глава"] + names
            self.char_tree["columns"] = cols
            self.char_tree.heading("Глава", text="Глава")
            self.char_tree.column("Глава", width=200)
            
            for n in names:
                self.char_tree.heading(n, text=n)
                self.char_tree.column(n, width=80, anchor="center")
            
            # Очистка
            for item in self.char_tree.get_children(): self.char_tree.delete(item)
            
            # Подсчет
            for ch in self.chapters:
                row = [ch['title']]
                content_lower = ch['content'].lower()
                for n in names:
                    count = content_lower.count(n.lower())
                    row.append(count)
                self.char_tree.insert("", "end", values=row)

        btn_run = tk.Button(input_frame, text="Анализ", command=run_analysis, bg=c['btn_bg'], fg=c['btn_fg_active'])
        btn_run.pack(side="left")

    # --- ТАБ 6: КОРРЕКТОР ---
    def setup_corrector_tab(self, parent):
        self.setup_generic_tree(parent, self.calculate_issues, ["Ошибка", "Контекст"], [150, 400])

    def calculate_issues(self, tree):
        # Ищем типичные ошибки
        # 1. Двойные пробелы
        # 2. Пробел перед запятой/точкой
        # 3. Отсутствие пробела после запятой/точки (сложнее, много ложных, берем простые случаи)
        
        lines = self.text.splitlines()
        for i, line in enumerate(lines):
            line = line.strip()
            if not line: continue
            
            # Двойные пробелы
            if "  " in line:
                tree.insert("", "end", values=("Двойной пробел", line.replace("  ", "[__]")))
                
            # Пробел перед знаком
            found = re.search(r'\s+([.,:;!?])', line)
            if found:
                tree.insert("", "end", values=("Пробел перед знаком", line.replace(found.group(0), f"[_]{found.group(1)}")))
            
            # Нет пробела после (запятая + буква)
            found = re.search(r'([.,:;!?])([а-яА-Яa-zA-Z])', line)
            if found:
                # Исключаем 1.2 (числа) или т.д.
                if not (found.group(1) == '.' and found.group(2).isdigit()): 
                    tree.insert("", "end", values=("Слитно знаки", line.replace(found.group(0), f"{found.group(1)}|{found.group(2)}")))


    # --- УТИЛИТА ДЛЯ ПРОСТЫХ ТАБЛИЦ ---
    def setup_generic_tree(self, parent, data_func, cols, widths):
        c = self.colors
        list_frame = tk.Frame(parent, bg=c['bg_main'])
        list_frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        tree = ttk.Treeview(list_frame, columns=cols, show="headings", height=15)
        for i, col in enumerate(cols):
            tree.heading(col, text=col)
            tree.column(col, width=widths[i] if i < len(widths) else 100)
            
        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=tree.yview,
                                 bg=c['scroll_thumb'], troughcolor=c['scrollbar'], 
                                 activebackground=c['scroll_active'], borderwidth=0)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        data_func(tree)


# --- НАСТРОЙКИ ---
class SettingsWindow:
    def __init__(self, parent, config_manager, on_save_callback):
        self.config_mgr = config_manager
        self.on_save = on_save_callback
        self.colors = self.config_mgr.get_colors()
        self.window = tk.Toplevel(parent)
        self.window.title("Настройки")
        self.window.geometry("350x450")
        self.window.configure(bg=self.colors['bg_main'])
        if self.config_mgr.get("current_theme") == "Dark":
            set_dark_title_bar(self.window)

        lbl_style = {'bg': self.colors['bg_main'], 'fg': self.colors['fg_main']}

        tk.Label(self.window, text="Разделитель глав:", **lbl_style).pack(pady=(15, 5))
        self.entry_kw = tk.Entry(self.window, bg=self.colors['bg_entry'], fg=self.colors['fg_entry'])
        self.entry_kw.insert(0, self.config_mgr.get("keyword"))
        self.entry_kw.pack()

        tk.Label(self.window, text="Тема оформления:", **lbl_style).pack(pady=(15, 5))
        self.theme_var = tk.StringVar(value=self.config_mgr.get("current_theme"))
        themes_frame = tk.Frame(self.window, bg=self.colors['bg_main'])
        themes_frame.pack()
        for theme in ["Dark", "Light", "Sepia"]:
            rb = tk.Radiobutton(themes_frame, text=theme, variable=self.theme_var, value=theme, 
                                bg=self.colors['bg_main'], fg=self.colors['fg_main'], selectcolor=self.colors['bg_entry'],
                                activebackground=self.colors['bg_main'], activeforeground=self.colors['fg_main'])
            rb.pack(side="left", padx=5)

        tk.Label(self.window, text="Шрифт текста:", **lbl_style).pack(pady=(15, 5))
        fonts = ["Georgia", "Arial", "Times New Roman", "Verdana", "Courier New", "Consolas", "Segoe UI"]
        self.font_family_var = tk.StringVar(value=self.config_mgr.get("font_family"))
        self.combo_font = ttk.Combobox(self.window, textvariable=self.font_family_var, values=fonts, state="readonly")
        self.combo_font.pack()

        tk.Label(self.window, text="Размер шрифта:", **lbl_style).pack(pady=(15, 5))
        self.font_size_var = tk.IntVar(value=self.config_mgr.get("font_size"))
        self.spin_size = tk.Spinbox(self.window, from_=8, to=40, textvariable=self.font_size_var, width=5)
        self.spin_size.pack()

        btn_save = tk.Button(self.window, text="Сохранить и Применить", command=self.save_and_close,
                             bg=self.colors['btn_bg'], fg=self.colors['btn_fg_active'], relief="flat", padx=10, pady=5)
        btn_save.pack(pady=30)

    def save_and_close(self):
        self.config_mgr.set("keyword", self.entry_kw.get().strip())
        self.config_mgr.set("current_theme", self.theme_var.get())
        self.config_mgr.set("font_family", self.font_family_var.get())
        try: self.config_mgr.set("font_size", int(self.font_size_var.get()))
        except: pass
        self.window.destroy()
        self.on_save()


# --- СПИСОК ГЛАВ ---
class ScrollableChapterList(tk.Frame):
    def __init__(self, parent, colors, on_click_callback):
        super().__init__(parent, bg=colors['sidebar_bg'])
        self.colors = colors
        self.on_click = on_click_callback
        self.chapter_widgets = [] 

        self.canvas = tk.Canvas(self, bg=colors['sidebar_bg'], highlightthickness=0)
        self.scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                      bg=colors['scroll_thumb'], troughcolor=colors['scrollbar'],
                                      activebackground=colors['scroll_active'], borderwidth=0)
        self.scrollable_frame = tk.Frame(self.canvas, bg=colors['sidebar_bg'])
        self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

        self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw", width=230)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: None) 

    def update_list(self, chapters, current_idx):
        for widget in self.scrollable_frame.winfo_children(): widget.destroy()
        self.chapter_widgets = []
        for i, ch in enumerate(chapters):
            bg_color = self.colors['select_bg'] if i == current_idx else self.colors['sidebar_bg']
            fg_color = "#ffffff" if i == current_idx else self.colors['fg_text']
            item_frame = tk.Frame(self.scrollable_frame, bg=bg_color, pady=5, padx=5)
            item_frame.pack(fill="x", pady=1)
            lbl = tk.Label(item_frame, text=ch['title'], bg=bg_color, fg=fg_color, 
                           wraplength=210, justify="left", font=("Arial", 10), anchor="w")
            lbl.pack(fill="x")
            lbl.bind("<Button-1>", lambda e, idx=i: self.on_click(idx))
            item_frame.bind("<Button-1>", lambda e, idx=i: self.on_click(idx))
            self.chapter_widgets.append({'frame': item_frame, 'lbl': lbl})

    def set_active(self, index):
        for i, widget in enumerate(self.chapter_widgets):
            if i == index:
                widget['frame'].config(bg=self.colors['select_bg'])
                widget['lbl'].config(bg=self.colors['select_bg'], fg="#ffffff")
            else:
                widget['frame'].config(bg=self.colors['sidebar_bg'])
                widget['lbl'].config(bg=self.colors['sidebar_bg'], fg=self.colors['fg_text'])


# --- ГЛАВНОЕ ПРИЛОЖЕНИЕ ---
# (BookAnalyzerApp и ReaderWindow остались без изменений логики, но включены в единый блок для целостности)
# ... Я повторю классы ReaderWindow и BookAnalyzerApp полностью, чтобы ты просто скопировал весь файл ...

class ReaderWindow:
    def __init__(self, parent, text_data, config_manager, filepath=None, start_chapter=0, start_yview=0.0):
        self.config_mgr = config_manager
        self.colors = self.config_mgr.get_colors()
        self.keyword = self.config_mgr.get("keyword")
        self.filepath = filepath

        self.window = tk.Toplevel(parent)
        self.window.title(f"Чтение")
        self.window.geometry("1100x750")
        self.window.configure(bg=self.colors['bg_main'])
        
        if self.config_mgr.get("current_theme") == "Dark":
            set_dark_title_bar(self.window)
        
        self.full_text = text_data
        self.chapters = []
        self.current_chapter_index = 0
        self.parse_text_by_chapters()
        if not self.chapters: self.chapters = [{'title': 'Весь текст / Без глав', 'content': self.full_text}]
        self.setup_ui()
        self.load_chapter(start_chapter, start_yview)

    def parse_text_by_chapters(self):
        # Дублирование логики парсинга (в идеале вынести в утилиту, но для целостности оставляем)
        lines = self.full_text.splitlines()
        pattern = re.compile(rf"^\s*{re.escape(self.keyword)}\s+[\d\.]+", re.IGNORECASE)
        current_title = "Вступление / Без названия"
        current_content = []
        found_chapters = []
        for line in lines:
            if pattern.match(line):
                if current_content or current_title != "Вступление / Без названия":
                    found_chapters.append({'title': current_title, 'content': "\n".join(current_content)})
                current_title = line.strip()
                current_content = [] 
            else:
                current_content.append(line)
        if current_content:
            found_chapters.append({'title': current_title, 'content': "\n".join(current_content)})
        self.chapters = found_chapters

    def setup_ui(self):
        c = self.colors
        left_container = tk.Frame(self.window, width=250, bg=c['sidebar_bg'])
        left_container.pack(side="left", fill="y")
        left_container.pack_propagate(False)

        tk.Label(left_container, text="Оглавление", bg=c['sidebar_bg'], fg=c['fg_text'], font=("Arial", 11, "bold")).pack(pady=10)
        self.sidebar = ScrollableChapterList(left_container, c, self.load_chapter)
        self.sidebar.pack(fill="both", expand=True)

        right_frame = tk.Frame(self.window, bg=c['bg_main'])
        right_frame.pack(side="right", fill="both", expand=True)

        toolbar = tk.Frame(right_frame, bg=c['bg_main'], pady=5)
        toolbar.pack(fill="x", padx=10)
        
        tk.Label(toolbar, text="Поиск:", bg=c['bg_main'], fg=c['fg_main']).pack(side="left")
        self.entry_search = tk.Entry(toolbar, bg=c['bg_entry'], fg=c['fg_entry'])
        self.entry_search.pack(side="left", padx=5)
        
        tk.Button(toolbar, text="🔍 В Главе", command=self.search_in_chapter, bg=c['btn_bg'], fg=c['btn_fg_active']).pack(side="left", padx=2)
        tk.Button(toolbar, text="📚 Везде", command=self.search_global, bg=c['btn_bg'], fg=c['btn_fg_active']).pack(side="left", padx=2)

        if self.filepath:
            tk.Button(toolbar, text="🔖 Сделать закладку", command=self.save_bookmark, bg=c['select_bg'], fg="#ffffff", relief="flat").pack(side="right", padx=10)

        text_container = tk.Frame(right_frame, bg=c['bg_main'])
        text_container.pack(fill="both", expand=True, padx=20, pady=5)

        self.scrollbar = tk.Scrollbar(text_container, orient="vertical", bg=c['scroll_thumb'], troughcolor=c['scrollbar'], activebackground=c['scroll_active'], borderwidth=0)
        self.scrollbar.pack(side="right", fill="y")

        font_style = (self.config_mgr.get("font_family"), self.config_mgr.get("font_size"))
        self.text_area = tk.Text(text_container, wrap="word", font=font_style, padx=30, pady=30, bg=c['bg_text'], fg=c['fg_text'], insertbackground=c['fg_text'], borderwidth=0, highlightthickness=0, yscrollcommand=self.scrollbar.set)
        self.text_area.pack(side="left", fill="both", expand=True)
        self.scrollbar.config(command=self.text_area.yview)
        self.text_area.tag_configure("center", justify='center', font=(font_style[0], int(font_style[1]*1.2), "bold"))
        self.text_area.tag_configure("highlight", background="yellow", foreground="black")

        nav_frame = tk.Frame(right_frame, pady=15, bg=c['bg_main'])
        nav_frame.pack(fill="x")
        self.btn_prev = tk.Button(nav_frame, text="< Пред. Глава", command=self.prev_chapter, bg=c['btn_bg'], fg=c['btn_fg_active'], relief="flat", font=("Arial", 10))
        self.btn_prev.pack(side="left", padx=30)
        self.lbl_info = tk.Label(nav_frame, text="", bg=c['bg_main'], fg=c['fg_main'], font=("Arial", 10))
        self.lbl_info.pack(side="left", expand=True)
        self.btn_next = tk.Button(nav_frame, text="След. Глава >", command=self.next_chapter, bg=c['btn_bg'], fg=c['btn_fg_active'], relief="flat", font=("Arial", 10))
        self.btn_next.pack(side="right", padx=30)

    def load_chapter(self, index, yview_pos=0.0):
        if index < 0 or index >= len(self.chapters): index = 0
        self.current_chapter_index = index
        self.sidebar.update_list(self.chapters, index)
        self.sidebar.set_active(index)
        
        chapter = self.chapters[self.current_chapter_index]
        self.text_area.config(state="normal")
        self.text_area.delete("1.0", "end")
        
        font_style = (self.config_mgr.get("font_family"), self.config_mgr.get("font_size"))
        self.text_area.configure(font=font_style)
        self.text_area.tag_configure("center", justify='center', font=(font_style[0], int(font_style[1]*1.2), "bold"))
        
        self.text_area.insert("end", f"{chapter['title']}\n\n", "center")
        self.text_area.insert("end", chapter['content'])
        self.text_area.yview_moveto(yview_pos)
        self.text_area.config(state="disabled")
        
        self.lbl_info.config(text=f"Глава {self.current_chapter_index + 1} из {len(self.chapters)}")
        self.btn_prev.config(state="normal" if self.current_chapter_index > 0 else "disabled")
        self.btn_next.config(state="normal" if self.current_chapter_index < len(self.chapters) - 1 else "disabled")

    def next_chapter(self):
        if self.current_chapter_index < len(self.chapters) - 1: self.load_chapter(self.current_chapter_index + 1)
    def prev_chapter(self):
        if self.current_chapter_index > 0: self.load_chapter(self.current_chapter_index - 1)

    def search_in_chapter(self):
        self.text_area.tag_remove("highlight", "1.0", "end")
        query = self.entry_search.get().strip()
        if not query: return
        start = "1.0"
        while True:
            start = self.text_area.search(query, start, stopindex="end", nocase=True)
            if not start: break
            end = f"{start}+{len(query)}c"
            self.text_area.tag_add("highlight", start, end)
            start = end
        first = self.text_area.search(query, "1.0", stopindex="end", nocase=True)
        if first: self.text_area.see(first)

    def search_global(self):
        query = self.entry_search.get().strip().lower()
        if not query: return
        matches = [f"• {ch['title']}" for ch in self.chapters if query in ch['content'].lower()]
        msg = "\n".join(matches) if matches else "Ничего не найдено"
        messagebox.showinfo("Результаты поиска", msg)

    def save_bookmark(self):
        if not self.filepath: return
        self.config_mgr.save_bookmark(self.filepath, self.current_chapter_index, self.text_area.yview()[0])
        messagebox.showinfo("Закладка", "Сохранено")


class BookAnalyzerApp:
    def __init__(self, root):
        self.root = root
        style = ttk.Style()
        style.theme_use("clam")
        
        self.config_mgr = ConfigManager()
        self.text_content = ""
        self.current_file_path = None
        self.CHARS_PER_PAGE_A4 = 1800
        self.CHARS_PER_PAGE_A5 = 1000
        self.WORDS_PER_MINUTE = 200
        self.setup_ui()

    def apply_theme(self):
        for widget in self.root.winfo_children(): widget.destroy()
        self.setup_ui()

    def setup_ui(self):
        c = self.config_mgr.get_colors()
        self.root.title("Анализатор текста v7.1")
        self.root.geometry("500x620")
        self.root.configure(bg=c['bg_main'])
        if self.config_mgr.get("current_theme") == "Dark": set_dark_title_bar(self.root)

        top = tk.Frame(self.root, bg=c['bg_main'])
        top.pack(fill="x", padx=10, pady=5)
        tk.Button(top, text="⚙ Настройки", command=self.open_settings, bg=c['btn_bg'], fg=c['btn_fg_active'], relief="flat").pack(side="right")

        f_load = tk.LabelFrame(self.root, text="Файл", padx=10, pady=10, bg=c['bg_main'], fg=c['fg_main'])
        f_load.pack(fill="x", padx=10, pady=5)
        tk.Button(f_load, text="Загрузить .txt", command=self.load_file, bg=c['btn_bg'], fg=c['btn_fg_active'], relief="flat").pack(side="left")
        self.lbl_filename = tk.Label(f_load, text="Файл не выбран", fg="gray", bg=c['bg_main'])
        self.lbl_filename.pack(side="left", padx=10)

        f_stats = tk.LabelFrame(self.root, text="Статистика", padx=10, pady=10, bg=c['bg_main'], fg=c['fg_main'])
        f_stats.pack(fill="both", expand=True, padx=10, pady=5)
        self.lbl_chars = self.create_stat_label(f_stats, "Символов:", c)
        self.lbl_words = self.create_stat_label(f_stats, "Слов:", c)
        self.lbl_a4 = self.create_stat_label(f_stats, "Листов A4:", c)
        self.lbl_a5 = self.create_stat_label(f_stats, "Листов A5:", c)
        self.lbl_time = self.create_stat_label(f_stats, "Время чтения:", c)

        f_btn = tk.Frame(self.root, bg=c['bg_main'])
        f_btn.pack(fill="x", padx=10, pady=10)
        self.btn_analytics = tk.Button(f_btn, text="📊 Лаборатория текста", command=self.open_analytics, bg=c['btn_bg'], fg=c['btn_fg'], relief="flat")
        self.btn_analytics.pack(fill="x", pady=2)
        self.btn_reader = tk.Button(f_btn, text="📖 Читать с начала", command=self.open_reader, font=("Arial", 10, "bold"), bg=c['select_bg'], fg=c['btn_fg'], pady=8, relief="flat")
        self.btn_reader.pack(fill="x", pady=5)
        self.btn_continue = tk.Button(f_btn, text="🔖 Продолжить с закладки", command=self.open_bookmark, font=("Arial", 10, "bold"), bg=c['highlight'], fg=c['fg_main'], pady=8, relief="flat")

    def create_stat_label(self, p, t, c):
        f = tk.Frame(p, bg=c['bg_main'])
        f.pack(fill="x", pady=2)
        tk.Label(f, text=t, anchor="w", bg=c['bg_main'], fg=c['fg_main']).pack(side="left")
        l = tk.Label(f, text="---", font=("Arial", 9, "bold"), bg=c['bg_main'], fg=c['select_bg'])
        l.pack(side="right")
        return l

    def open_settings(self): SettingsWindow(self.root, self.config_mgr, self.apply_theme)
    
    def load_file(self):
        path = filedialog.askopenfilename(filetypes=[("Text Files", "*.txt")])
        if not path: return
        try:
            try: 
                with open(path, 'r', encoding='utf-8') as f: self.text_content = f.read()
            except: 
                with open(path, 'r', encoding='cp1251') as f: self.text_content = f.read()
            self.current_file_path = path
            self.lbl_filename.config(text=os.path.basename(path), fg=self.config_mgr.get_colors()['fg_main'])
            
            # Обновление статистики
            text = self.text_content
            self.lbl_chars.config(text=f"{len(text):,}".replace(",", " "))
            self.lbl_words.config(text=f"{len(text.split()):,}".replace(",", " "))
            self.lbl_a4.config(text=str(math.ceil(len(text)/self.CHARS_PER_PAGE_A4)))
            self.lbl_a5.config(text=str(math.ceil(len(text)/self.CHARS_PER_PAGE_A5)))
            mins = math.ceil(len(text.split())/self.WORDS_PER_MINUTE)
            self.lbl_time.config(text=f"{mins} мин" if mins < 60 else f"{mins//60} ч {mins%60} мин")
            
            # Активация кнопок
            c = self.config_mgr.get_colors()
            self.btn_reader.config(fg=c['btn_fg_active'])
            self.btn_analytics.config(fg=c['btn_fg_active'])
            if self.config_mgr.get_bookmark(path): self.btn_continue.pack(fill="x", pady=2)
            else: self.btn_continue.pack_forget()
        except Exception as e: messagebox.showerror("Ошибка", f"{e}")

    def open_reader(self):
        if self.text_content: ReaderWindow(self.root, self.text_content, self.config_mgr, self.current_file_path)
        self.root.after(1000, self.check_bm)
    def open_bookmark(self):
        if self.current_file_path:
            bm = self.config_mgr.get_bookmark(self.current_file_path)
            if bm: ReaderWindow(self.root, self.text_content, self.config_mgr, self.current_file_path, bm['chapter'], bm['yview'])
        self.root.after(1000, self.check_bm)
    def open_analytics(self):
        if self.text_content: AnalyticsWindow(self.root, self.text_content, self.config_mgr)
    def check_bm(self):
        if self.current_file_path and self.config_mgr.get_bookmark(self.current_file_path): self.btn_continue.pack(fill="x", pady=2)

if __name__ == "__main__":
    root = tk.Tk()
    app = BookAnalyzerApp(root)
    root.mainloop()









    