#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
非OA出版商搜索功能演示脚本
"""

def demo_list_publishers():
    """列出支持的出版商"""
    import subprocess
    import sys
    
    print("=" * 70)
    print("演示1: 列出所有支持的非OA出版商")
    print("=" * 70)
    
    cmd = [sys.executable, "open_oa_paper_tool_patched.py", "mine", "--list-publishers"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)
    if result.stderr:
        print("错误:", result.stderr)


def demo_search_non_oa():
    """演示非OA出版商搜索"""
    import subprocess
    import sys
    
    print("\n" + "=" * 70)
    print("演示2: 搜索非OA出版商论文")
    print("=" * 70)
    print("搜索关键词: 'machine learning'")
    print("年份: 2023-2024")
    print("最大结果: 20")
    print("-" * 70)
    
    cmd = [
        sys.executable, 
        "open_oa_paper_tool_patched.py",
        "mine",
        "--query", "machine learning",
        "--year-from", "2023",
        "--year-to", "2024",
        "--max", "20",
        "--top", "20",
        "--non-oa",
        "--csv", "demo_non_oa_results.csv"
    ]
    
    print("执行命令:", " ".join(cmd))
    print("-" * 70)
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)
    if result.stderr:
        print("错误:", result.stderr)


def demo_search_specific_publishers():
    """演示搜索特定期刊出版商"""
    import subprocess
    import sys
    
    print("\n" + "=" * 70)
    print("演示3: 搜索特定出版商（Elsevier + Springer）")
    print("=" * 70)
    print("搜索关键词: 'deep learning'")
    print("出版商: Elsevier, Springer")
    print("-" * 70)
    
    cmd = [
        sys.executable,
        "open_oa_paper_tool_patched.py",
        "mine",
        "--query", "deep learning",
        "--year-from", "2023",
        "--max", "15",
        "--top", "15",
        "--non-oa",
        "--publishers", "Elsevier", "Springer",
        "--csv", "demo_specific_publishers.csv"
    ]
    
    print("执行命令:", " ".join(cmd))
    print("-" * 70)
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)
    if result.stderr:
        print("错误:", result.stderr)


def show_csv_preview():
    """显示CSV预览"""
    import pandas as pd
    from pathlib import Path
    
    print("\n" + "=" * 70)
    print("CSV结果预览")
    print("=" * 70)
    
    for csv_file in ["demo_non_oa_results.csv", "demo_specific_publishers.csv"]:
        if Path(csv_file).exists():
            print(f"\n文件: {csv_file}")
            print("-" * 70)
            try:
                df = pd.read_csv(csv_file)
                # 显示关键列
                display_cols = ['rank', 'title', 'year', 'publisher', 'access_type', 'venue']
                available_cols = [c for c in display_cols if c in df.columns]
                print(df[available_cols].head(5).to_string(index=False))
                print(f"\n总行数: {len(df)}")
            except Exception as e:
                print(f"读取失败: {e}")


if __name__ == "__main__":
    import sys
    
    print("\n" + "=" * 70)
    print("PaperTool 非OA出版商搜索功能演示")
    print("=" * 70)
    
    if "--help" in sys.argv or "-h" in sys.argv:
        print("""
用法: python demo_non_oa.py [选项]

选项:
  --list       仅演示列出出版商
  --search     仅演示搜索功能
  --preview    显示CSV预览
  --all        运行所有演示（默认）

示例:
  python demo_non_oa.py --list
  python demo_non_oa.py --search
  python demo_non_oa.py --all
        """)
        sys.exit(0)
    
    run_list = "--all" in sys.argv or "--list" in sys.argv or len(sys.argv) == 1
    run_search = "--all" in sys.argv or "--search" in sys.argv or len(sys.argv) == 1
    run_preview = "--all" in sys.argv or "--preview" in sys.argv or len(sys.argv) == 1
    
    if run_list:
        demo_list_publishers()
    
    if run_search:
        demo_search_non_oa()
        demo_search_specific_publishers()
    
    if run_preview:
        show_csv_preview()
    
    print("\n" + "=" * 70)
    print("演示完成！")
    print("=" * 70)
    print("\n提示:")
    print("  - 查看生成的CSV文件了解详细结果")
    print("  - 使用 GUI 界面: python ooa_tool_gui.py")
    print("  - 查看更多帮助: python open_oa_paper_tool_patched.py --help")
