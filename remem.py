import discord
from discord.ext import commands, tasks
import yfinance as yfinance
import datetime
import asyncio
import requests
from email.utils import parsedate_to_datetime
import os
from dotenv import load_dotenv

# 載入 .env 檔案 (在 Railway 上執行時，這行不會報錯，會自動去抓 Railway 後台的變數)
load_dotenv()

# ================= 設定區 =================

# 1. 透過環境變數安全讀取 Token (請在 .env 或 Railway 後台設定 DISCORD_TOKEN)
TOKEN = os.getenv('DISCORD_TOKEN')

# 安全機制：如果抓不到 Token，直接停止執行並報錯
if not TOKEN:
    raise ValueError("❌ 找不到 DISCORD_TOKEN！請確認 .env 檔案或 Railway 環境變數是否已設定。")

TARGET_CHANNEL_ID = 1476184281566150792

# 自動播報時間設定 (24小時制，台灣時間)
REPORT_TIME = "20:00"
# =========================================

intents = discord.Intents.all()
bot = commands.Bot(command_prefix='!', intents=intents)

# 🇺🇸 美股配置
US_TARGETS = {
    "🔴 DRAM 指標": [("MU", "美光")],
    "🟡 NAND 指標": [("SNDK", "SanDisk")],
    "🔵 HDD 指標": [("WDC", "威騰"), ("STX", "希捷")]
}

# 🇹🇼 台股配置
MEMORY_STOCKS = {
    "🏭 製造與顆粒": [
        ("6770", "力積電"), ("2344", "華邦電"), ("2408", "南亞科"), ("2337", "旺宏")
    ],
    "📦 模組與通路": [
        ("4967", "十銓"), ("8271", "宇瞻"), ("4973", "廣穎"), ("3260", "威剛"), ("2451", "創見")
    ],
    "🧠 控制 IC": [
        ("6239", "力成"), ("3006", "鈺創"), ("8299", "群聯")
    ],
    "🔧 封裝與測試": [
        ("8150", "南茂"), ("8131", "福懋科"), ("8110", "華東")
    ]
}

def get_real_date():
    """🌍 網路校時：抓取真實台灣時間日期"""
    try:
        res = requests.head("https://www.google.com", timeout=5)
        if 'Date' in res.headers:
            gmt_time = parsedate_to_datetime(res.headers['Date'])
            tw_time = gmt_time + datetime.timedelta(hours=8)
            return tw_time.date()
    except Exception as e:
        print(f"校時失敗: {e}")
    # 備案：本地轉換
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8)).date()

def fetch_data():
    """負責向 yfinance 抓取資料的核心邏輯 (同步函數)"""
    ANSI_RED = "\u001b[0;31m"    
    ANSI_GREEN = "\u001b[0;32m"  
    ANSI_YELLOW = "\u001b[0;33m" 
    ANSI_WHITE = "\u001b[0;37m"  
    ANSI_RESET = "\u001b[0m"

    end_date = get_real_date()
    start_date = end_date - datetime.timedelta(days=10) 
    print(f"📅 系統校正日期範圍：{start_date} ~ {end_date}")

    # --- 1. 美股區塊 ---
    us_display = []
    for cat, targets in US_TARGETS.items():
        block_str = f"**{cat}**\n```ansi\n"
        for sym, name in targets:
            try:
                data = yfinance.Ticker(sym).history(start=start_date, end=end_date + datetime.timedelta(days=1))
                if len(data) >= 2:
                    now = data['Close'].iloc[-1]
                    prev = data['Close'].iloc[-2]
                    change = ((now - prev) / prev) * 100
                    
                    if change > 0: color = ANSI_RED
                    elif change < 0: color = ANSI_GREEN
                    else: color = ANSI_WHITE
                    
                    # 顏色精準上在漲跌幅數字上
                    pct_str = f"{change:+.2f}%"
                    row = f"{name.ljust(8)} ${now:<7.2f} {color}{pct_str}{ANSI_RESET}\n"
                    block_str += row
            except Exception as e: 
                print(f"美股抓取錯誤 {sym}: {e}")
        block_str += "```"
        us_display.append(block_str)

    # --- 2. 台股區塊 ---
    total_change = 0
    valid_count = 0
    cat_results = {}

    for cat, stocks in MEMORY_STOCKS.items():
        block_content = f"```ansi\n" 
        stock_data_list = []
        
        for code, name in stocks:
            try:
                ticker = f"{code}.TW"
                df = yfinance.Ticker(ticker).history(start=start_date, end=end_date + datetime.timedelta(days=1))
                if df.empty:
                    ticker = f"{code}.TWO"
                    df = yfinance.Ticker(ticker).history(start=start_date, end=end_date + datetime.timedelta(days=1))
                
                if len(df) >= 2:
                    close = df['Close'].iloc[-1]
                    prev_close = df['Close'].iloc[-2]
                    change = ((close - prev_close) / prev_close) * 100
                    
                    # 確保成交量正確換算為「張」 (yfinance台股預設為股)
                    vol_today = df['Volume'].iloc[-1]
                    vol_yest = df['Volume'].iloc[-2]
                    vol_lots = int(vol_today / 1000) if not df['Volume'].isna().iloc[-1] else 0
                    
                    # 🔥 爆量判斷：今日量 > 昨日量 1.5 倍 且 張數 > 500
                    is_burst = vol_today > (vol_yest * 1.5) and vol_lots > 500

                    stock_data_list.append({
                        'code': code, 'name': name, 'price': close, 'change': change,
                        'vol': vol_lots, 'is_burst': is_burst
                    })
                    total_change += change
                    valid_count += 1
            except Exception as e: 
                print(f"台股抓取錯誤 {code}: {e}")
        
        # 排序：漲幅高的排上面
        stock_data_list.sort(key=lambda x: x['change'], reverse=True)

        for s in stock_data_list:
            if s['change'] > 0: color = ANSI_RED
            elif s['change'] < 0: color = ANSI_GREEN
            else: color = ANSI_WHITE
            
            if s['is_burst']:
                vol_color = ANSI_YELLOW
                burst_mark = " 🔥"
            else:
                vol_color = ANSI_WHITE
                burst_mark = ""

            # 排版對齊，顏色只套用在漲跌幅
            id_name = f"{s['code']} {s['name']}".ljust(9)
            price_str = f"{s['price']:.1f}".rjust(6)
            pct_str = f"{s['change']:+.1f}%".rjust(7)
            vol_str = f"{s['vol']:,}張".rjust(9) 
            
            # 組合字串
            block_content += f"{id_name} {price_str} {color}{pct_str}{ANSI_RESET} {vol_color}{vol_str}{burst_mark}{ANSI_RESET}\n"
            
        block_content += "```"
        cat_results[cat] = block_content

    avg_change = total_change / valid_count if valid_count > 0 else 0
    return us_display, cat_results, avg_change, end_date

async def send_report(channel):
    msg = await channel.send("📊 **正在從網頁抓取最新盤後資料，請稍候...**")
    
    # 🛠️ 關鍵優化：將同步的 yfinance 抓取放入背景執行，避免卡死機器人
    try:
        us_list, cat_res, avg_chg, data_date = await asyncio.to_thread(fetch_data)
        
        embed_color = 0xff4757 if avg_chg > 0 else 0x2ecc71
        
        embed = discord.Embed(
            title=f"💾 全球記憶體戰情室 | {data_date}",
            description="美股四大指標與台股供應鏈連動分析",
            color=embed_color
        )

        for item in us_list:
            embed.add_field(name="\u200b", value=item, inline=True)

        therm = "🔥 資金湧入" if avg_chg > 0.5 else "🧊 資金撤退" if avg_chg < -0.5 else "⚖️ 多空平衡"
        embed.add_field(name=f"🇹🇼 台股族群熱度：{therm}", value=f"平均漲跌幅：**{avg_chg:+.2f}%**", inline=False)

        for cat, content in cat_res.items():
            if "```ansi\n```" not in content: # 避免送出空板塊
                embed.add_field(name=f"**{cat}**", value=content, inline=False)

        embed.set_footer(text="紅色=漲幅 ｜ 綠色=跌幅 ｜ 黃色數字+🔥=爆量")
        
        await msg.edit(content=None, embed=embed)
    except Exception as e:
        await msg.edit(content=f"❌ 抓取資料時發生錯誤：`{e}`")

@tasks.loop(minutes=1)
async def schedule_task():
    # 強制使用台灣時間 (UTC+8) 判斷，避免伺服器時區問題
    tw_time = datetime.datetime.utcnow() + datetime.timedelta(hours=8)
    now = tw_time.strftime("%H:%M")
    
    if now == REPORT_TIME and TARGET_CHANNEL_ID:
        ch = bot.get_channel(TARGET_CHANNEL_ID)
        if ch: 
            await send_report(ch)
        await asyncio.sleep(61) # 確保同一分鐘內不會重複發送

@bot.command()
async def memory(ctx):
    await send_report(ctx.channel)

@bot.event
async def on_ready():
    print(f'💎 烈火爆量版機器人 {bot.user} 已上線！')
    
    # 確保定時任務啟動
    if not schedule_task.is_running():
        schedule_task.start()
        print(f"⏰ 定時播報任務已啟動！(設定時間: {REPORT_TIME} 台灣時間)")

bot.run(TOKEN)