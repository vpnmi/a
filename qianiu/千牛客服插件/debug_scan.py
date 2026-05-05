from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
import time
import os

# 使用之前相同的配置目录，确保不用重新登录
profile_dir = os.path.join(os.getcwd(), "qianniu_chrome_profile")
chrome_options = Options()
chrome_options.add_argument(f"user-data-dir={profile_dir}")
chrome_options.add_argument("--disable-infobars")

driver = webdriver.Chrome(options=chrome_options)
driver.get("https://market.m.taobao.com/app/qn/im-history-search/index.html")

print("正在打开页面... 请确保您已经登录...")
time.sleep(5) # 给一点时间加载

# 1. 截图保存
screenshot_path = "debug_page.png"
driver.save_screenshot(screenshot_path)
print(f"已保存页面截图: {screenshot_path}")

# 2. 遍历查找输入框
print("-" * 30)
print("正在扫描主页面...")
inputs = driver.find_elements(By.TAG_NAME, "input")
print(f"主页面发现 {len(inputs)} 个输入框:")
for i, inp in enumerate(inputs):
    try:
        ph = inp.get_attribute("placeholder")
        cls = inp.get_attribute("class")
        visible = inp.is_displayed()
        print(f"  [{i}] Placeholder='{ph}' | Class='{cls}' | Visible={visible}")
    except:
        pass

# 3. 遍历 iframe
frames = driver.find_elements(By.TAG_NAME, "iframe")
print("-" * 30)
print(f"主页面发现 {len(frames)} 个 iframe。正在深入分析...")

for idx, frame in enumerate(frames):
    print(f"\n>>> 进入第 {idx+1} 个 iframe...")
    try:
        driver.switch_to.frame(frame)
        sub_inputs = driver.find_elements(By.TAG_NAME, "input")
        print(f"    在此 iframe 包发现 {len(sub_inputs)} 个输入框:")
        for j, sub_inp in enumerate(sub_inputs):
            try:
                ph = sub_inp.get_attribute("placeholder")
                cls = sub_inp.get_attribute("class")
                visible = sub_inp.is_displayed()
                print(f"    [Frame-{idx}-{j}] Placeholder='{ph}' | Class='{cls}' | Visible={visible}")
            except:
                pass
        driver.switch_to.default_content()
    except Exception as e:
        print(f"    无法进入此 iframe: {e}")
        driver.switch_to.default_content()

print("\n诊断完成！请把上面的输出信息告诉我，或者按回车退出。")
input("Press Enter...")
driver.quit()
