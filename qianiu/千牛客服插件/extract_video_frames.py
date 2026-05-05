"""
视频帧提取器 - 提取视频关键帧进行分析
"""

import cv2
import os

def extract_video_frames(video_path, output_dir="video_frames", num_frames=10):
    """
    从视频中提取关键帧
    
    Args:
        video_path: 视频文件路径
        output_dir: 输出目录
        num_frames: 要提取的帧数
    """
    print(f"正在分析视频: {video_path}")
    
    # 创建输出目录
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    # 打开视频
    cap = cv2.VideoCapture(video_path)
    
    if not cap.isOpened():
        print("错误：无法打开视频文件")
        return
    
    # 获取视频信息
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    duration = total_frames / fps if fps > 0 else 0
    
    print(f"\n视频信息:")
    print(f"  总帧数: {total_frames}")
    print(f"  帧率: {fps:.2f} FPS")
    print(f"  时长: {duration:.2f} 秒")
    
    # 计算要提取的帧位置
    frame_indices = [int(i * total_frames / num_frames) for i in range(num_frames)]
    
    print(f"\n正在提取 {num_frames} 个关键帧...")
    
    extracted = 0
    for i, frame_idx in enumerate(frame_indices):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        
        if ret:
            output_path = os.path.join(output_dir, f"frame_{i+1:02d}_at_{frame_idx}.jpg")
            cv2.imwrite(output_path, frame)
            time_sec = frame_idx / fps if fps > 0 else 0
            print(f"  [OK] Frame {i+1}/{num_frames} saved: {output_path} (time: {time_sec:.2f}s)")
            extracted += 1
        else:
            print(f"  [FAIL] Frame {i+1} extraction failed")
    
    cap.release()
    
    print(f"\n完成！成功提取 {extracted} 个帧到目录: {output_dir}")
    return extracted

if __name__ == "__main__":
    video_file = "下载.mp4"
    
    if os.path.exists(video_file):
        extract_video_frames(video_file, num_frames=15)
    else:
        print(f"错误：找不到视频文件 {video_file}")
