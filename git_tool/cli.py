import click
import requests
import sys
import os
import questionary
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict

# Import from local modules
from config_manager import load_config, get_config_path
from gitlab_api import GitLabAPI, GitLabAPIError

TOOL_NAME = "git-tool"
VERSION = "1.5.2"  # 版本号：主版本.次版本.修订号

def safe_input(prompt):
    """安全的输入函数，正确处理 Ctrl+C"""
    try:
        click.echo(prompt, nl=False)
        return input().strip()
    except (KeyboardInterrupt, EOFError):
        click.echo("")
        return None
    except SystemExit:
        click.echo("")
        return None
    except Exception as e:
        click.secho(f"\n输入错误: {e}", fg='red')
        return None

def print_header():
    click.clear()
    click.secho(f"=========================================", fg='cyan', bold=True)
    click.secho(f"         {TOOL_NAME} v{VERSION}", fg='cyan', bold=True)
    click.secho(f"=========================================", fg='cyan', bold=True)

def get_api_client():
    config_path = get_config_path()
    try:
        config = load_config(config_path)
        return GitLabAPI(config["gitlab_url"], config["access_token"])
    except (ValueError, IOError):
        click.secho("未找到配置或配置无效。", fg='yellow')
        if questionary.confirm("是否立即进行配置？", default=True, auto_enter=False).ask():
            try:
                load_config(config_path, initialize=True)
                return get_api_client()
            except Exception as e:
                click.secho(f"配置失败: {e}", fg='red')
                sys.exit(1)
        else:
            sys.exit(1)

def search_repos(api: GitLabAPI, branch_name: str, keyword: str = "") -> List[Dict]:
    """Search for repositories containing the branch and return a list of project dicts.
    
    Args:
        api: GitLabAPI instance
        branch_name: Branch name to search for
        keyword: Optional project name keyword to filter projects (empty = all projects)
    """
    if keyword:
        click.secho(f"正在搜索名称包含 '{keyword}' 的项目...", fg='cyan')
    else:
        click.secho(f"正在搜索所有项目...", fg='cyan')
    
    try:
        # Use keyword filter if provided
        all_projects = api.get_projects_by_keyword(keyword)
        
        if not all_projects:
            if keyword:
                click.secho(f"未找到名称包含 '{keyword}' 的项目。", fg='yellow')
            else:
                click.secho("未找到任何项目。", fg='yellow')
            return []
        
        click.secho(f"在 {len(all_projects)} 个项目中搜索分支 '{branch_name}'...", fg='cyan')
        matching_projects = []
        with click.progressbar(all_projects, label='扫描项目中') as bar:
            for project in bar:
                if not project.get("id") or not project.get("name_with_namespace"):
                    continue
                if api.check_branch_exists(project["id"], branch_name):
                    matching_projects.append(project)
        
        if not matching_projects:
            click.secho(f"未找到包含分支 '{branch_name}' 的仓库。", fg='yellow')
            return []
            
        click.secho(f"找到了 {len(matching_projects)} 个仓库。", fg='green')
        return matching_projects
    except Exception as e:
        click.secho(f"搜索仓库时出错: {e}", fg='red')
        return []

def select_repos(projects: List[Dict], initial_states: Dict[int, bool] = None) -> tuple[List[Dict], Dict[int, bool]]:
    """Interactive checkbox selection for repositories with select all/clear all functionality.
    
    Args:
        projects: List of project dictionaries
        initial_states: Optional dictionary of initial checked states {index: bool}
    
    Returns:
        Tuple of (selected_projects, final_states)
        - selected_projects: List of selected project dictionaries
        - final_states: Dictionary of final checked states for recovery
    """
    if not projects:
        return [], {}
    
    # 跟踪每个项目的选中状态
    if initial_states is not None:
        checked_states = initial_states.copy()
    else:
        checked_states = {i: True for i in range(len(projects))}  # 默认全部选中
    
    while True:
        # 清屏，避免界面累加
        click.clear()
        
        # 构建选项列表
        choices = []
        
        # 控制选项
        all_checked = all(checked_states.values())
        none_checked = not any(checked_states.values())
        
        if all_checked:
            select_all_text = "[v] 全选所有仓库 (已全选)"
        else:
            select_all_text = "[ ] 全选所有仓库"
            
        if none_checked:
            clear_all_text = "[v] 取消全选 (已全取消)"
        else:
            clear_all_text = "[ ] 取消全选"
        
        choices.append(questionary.Choice(select_all_text, value="__SELECT_ALL__", checked=False))
        choices.append(questionary.Choice(clear_all_text, value="__CLEAR_ALL__", checked=False))
        choices.append(questionary.Choice("-" * 50, value="__SEPARATOR__", disabled=True))
        
        # 仓库列表
        for i, p in enumerate(projects):
            checked = checked_states[i]
            prefix = "[v]" if checked else "[ ]"
            choices.append(questionary.Choice(
                title=f"{prefix} {p['name_with_namespace']}",
                value={"index": i, "project": p},
                checked=checked
            ))
        
        choices.append(questionary.Choice("-" * 50, value="__SEPARATOR2__", disabled=True))
        choices.append(questionary.Choice("[确认选择并完成]", value="__CONFIRM__", checked=False))
        choices.append(questionary.Choice("[取消并返回]", value="__CANCEL__", checked=False))
        
        selected = questionary.checkbox(
            f"找到 {len(projects)} 个仓库，请选择要操作的仓库 (空格=选择/取消，回车=确认)：",
            choices=choices,
            style=questionary.Style([
                ('qmark', 'fg:#673ab7 bold'),
                ('question', 'bold'),
                ('answer', 'fg:#f44336 bold'),
                ('pointer', 'fg:#673ab7 bold'),
                ('highlighted', 'fg:#4caf50 bold'),
                ('selected', 'fg:#4caf50'),
                ('separator', 'fg:#cc5454'),
                ('instruction', ''),
                ('text', ''),
                ('disabled', 'fg:#858585 italic')
            ]),
            instruction="(按空格键选择/取消，回车键确认，选择 确认选择并完成 结束)",
            mouse_support=False
        ).ask()
        
        # 处理未选择任何项的情况（用户按了Ctrl+C或中断）
        if selected is None:
            return [], checked_states
        
        # 检查选中了哪些控制选项
        has_confirm = "__CONFIRM__" in selected if selected else False
        has_cancel = "__CANCEL__" in selected if selected else False
        has_select_all = "__SELECT_ALL__" in selected if selected else False
        has_clear_all = "__CLEAR_ALL__" in selected if selected else False
        
        # 优先处理确认和取消
        if has_cancel:
            return [], checked_states
        
        if has_confirm:
            # 返回当前选中的仓库和最终状态
            selected_projects = [projects[i] for i, checked in checked_states.items() if checked]
            return selected_projects, checked_states
        
        # 处理全选/取消全选控制选项
        if has_select_all:
            for i in checked_states:
                checked_states[i] = True
            # 继续循环显示更新后的状态
            continue
        
        if has_clear_all:
            for i in checked_states:
                checked_states[i] = False
            # 继续循环显示更新后的状态
            continue
        
        # 更新单个仓库的选中状态
        # 从 selected 中过滤出仓库项（包含 index 的字典）
        # 注意：selected 可能包含控制选项（字符串），需要过滤掉
        new_checked_states = {i: False for i in range(len(projects))}
        
        if selected:
            for item in selected:
                # 只处理仓库项（字典类型，包含 index 键）
                if isinstance(item, dict) and "index" in item:
                    new_checked_states[item["index"]] = True
        
        checked_states = new_checked_states
        
        # 如果没有选择控制选项，只是更新了仓库选中状态，继续循环让用户可以再次操作
        # 用户可以继续勾选/取消其他仓库，或者选择"确认选择并完成"

def confirm_repo_selection(selected_repos: List[Dict]) -> str:
    """Display confirmation page with selected repositories and action choices.
    
    Args:
        selected_repos: List of selected project dictionaries
    
    Returns:
        "confirm" - User confirmed selection
        "back" - User wants to go back and reselect
        None - User cancelled (Ctrl+C)
    """
    click.clear()
    click.secho("\n已选择的仓库列表：", fg='cyan', bold=True)
    click.echo("-" * 60)
    
    for i, repo in enumerate(selected_repos, 1):
        click.echo(f"{i}. {repo['name_with_namespace']}")
    
    if not selected_repos:
        click.secho("\n(未选择任何仓库)", fg='yellow')
    
    click.echo("-" * 60)
    click.echo("")
    
    action = questionary.select(
        "请选择操作：",
        choices=[
            questionary.Choice("[继续] 确认选择并继续", value="confirm"),
            questionary.Choice("[取消] 放弃操作", value="cancel"),
        ],
        style=questionary.Style([
            ('qmark', 'fg:#673ab7 bold'),
            ('question', 'bold'),
            ('answer', 'fg:#f44336 bold'),
            ('pointer', 'fg:#673ab7 bold'),
            ('highlighted', 'fg:#4caf50 bold'),
            ('selected', 'fg:#4caf50'),
            ('separator', 'fg:#cc5454'),
            ('instruction', ''),
            ('text', ''),
            ('disabled', 'fg:#858585 italic')
        ]),
        instruction="(使用上下箭头键选择)",
        mouse_support=False
    ).ask()
    
    return action

def action_search_branch(api: GitLabAPI):
    branch = safe_input("请输入要搜索的分支名称：")
    if branch is None or not branch:
        return
    
    keyword = safe_input("请输入项目名关键字筛选（直接回车搜索所有项目）：")
    if keyword is None:
        return
    
    repos = search_repos(api, branch, keyword)
    if repos:
        click.secho("\n匹配的仓库：", bold=True)
        for repo in repos:
            click.echo(f" - {repo['name_with_namespace']}")
    
    click.pause(info="按任意键返回主菜单...")

def action_tag_branch(api: GitLabAPI):
    source_branch = safe_input("请输入源分支名称（Tag 来源）：")
    if source_branch is None or not source_branch:
        return

    keyword = safe_input("请输入项目名关键字筛选（直接回车搜索所有项目）：")
    if keyword is None:
        return
    
    repos = search_repos(api, source_branch, keyword)
    if not repos:
        click.pause(info="按任意键返回主菜单...")
        return

    # 外层循环：仓库选择
    saved_states = None
    selected_repos = None
    
    while True:
        selected_repos, final_states = select_repos(repos, saved_states)
        
        # 检查是否选择了仓库（用户可能取消）
        if selected_repos is None:
            click.secho("已取消操作。", fg='yellow')
            click.pause(info="按任意键返回主菜单...")
            return
        
        if not selected_repos:
            click.secho("未选择任何仓库，请至少选择一个。", fg='yellow')
            click.pause(info="按任意键返回主菜单...")
            return
        
        # 内层循环：分支选择（含返回功能）
        while True:
            ref_branch = questionary.select(
                "请选择 Tag 的基准分支：",
                choices=["master", "main", "其他 (手动输入)", "返回上一步 (重新选择仓库)"],
                style=questionary.Style([
                        ('qmark', 'fg:#673ab7 bold'),
                        ('question', 'bold'),
                        ('answer', 'fg:#f44336 bold'),
                        ('pointer', 'fg:#673ab7 bold'),
                        ('highlighted', 'fg:#4caf50 bold'),
                        ('selected', 'fg:#4caf50'),
                        ('separator', 'fg:#cc5454'),
                        ('instruction', ''),
                        ('text', ''),
                        ('disabled', 'fg:#858585 italic')
                ]),
                instruction="(使用上下箭头键选择)",
                mouse_support=False
            ).ask()
            
            if ref_branch == "返回上一步 (重新选择仓库)":
                # 保存当前选择状态，返回外层循环
                saved_states = final_states
                click.clear()
                break
            
            # 处理其他分支选择
            if ref_branch == "其他 (手动输入)":
                ref_branch = safe_input("请输入基准分支名称：")
                if ref_branch is None or not ref_branch:
                    continue
            
            # 成功选择分支，跳出内层循环继续执行
            break
        
        # 如果选择了分支（不是返回），跳出外层循环
        if ref_branch != "返回上一步 (重新选择仓库)":
            break
    
    tag_name = f"{ref_branch}-{datetime.now().strftime('%Y%m%d')}"
    
    # 清屏并显示已选仓库列表
    click.clear()
    click.secho("\n准备创建 Tag，已选择的仓库：", fg='cyan', bold=True)
    click.echo("-" * 60)
    for i, repo in enumerate(selected_repos, 1):
        click.echo(f"{i}. {repo['name_with_namespace']}")
    click.echo("-" * 60)
    click.echo("")
    
    if not questionary.confirm(f"是否在以上 {len(selected_repos)} 个仓库上创建 Tag '{tag_name}'？", default=True, auto_enter=False).ask():
        return

    click.echo("")
    for repo in selected_repos:
        try:
            result = api.create_tag(repo["id"], tag_name, ref_branch)
            if result["success"]:
                click.secho(f"[OK] {repo['name_with_namespace']}: Tag 创建成功。", fg='green')
            else:
                click.secho(f"[FAIL] {repo['name_with_namespace']}: {result['message']}", fg='red')
        except Exception as e:
            click.secho(f"[ERROR] {repo['name_with_namespace']}: {e}", fg='red')
    
    click.pause(info="按任意键返回主菜单...")

def action_merge_branch(api: GitLabAPI):
    source_branch = safe_input("请输入源分支名称（要合并的分支）：")
    if source_branch is None or not source_branch:
        return
    
    keyword = safe_input("请输入项目名关键字筛选（直接回车搜索所有项目）：")
    if keyword is None:
        return

    repos = search_repos(api, source_branch, keyword)
    if not repos:
        click.pause(info="按任意键返回主菜单...")
        return

    # 外层循环：仓库选择
    saved_states = None
    selected_repos = None
    
    while True:
        selected_repos, final_states = select_repos(repos, saved_states)
        
        # 检查是否选择了仓库（用户可能取消）
        if selected_repos is None:
            click.secho("已取消操作。", fg='yellow')
            click.pause(info="按任意键返回主菜单...")
            return
        
        if not selected_repos:
            click.secho("未选择任何仓库，请至少选择一个。", fg='yellow')
            click.pause(info="按任意键返回主菜单...")
            return
        
        # 内层循环：目标分支选择（含返回功能）
        while True:
            target_branch = questionary.select(
                "选择目标分支：",
                choices=["sit", "dev", "master", "其他 (手动输入)", "返回上一步 (重新选择仓库)"],
                style=questionary.Style([
                        ('qmark', 'fg:#673ab7 bold'),
                        ('question', 'bold'),
                        ('answer', 'fg:#f44336 bold'),
                        ('pointer', 'fg:#673ab7 bold'),
                        ('highlighted', 'fg:#4caf50 bold'),
                        ('selected', 'fg:#4caf50'),
                        ('separator', 'fg:#cc5454'),
                        ('instruction', ''),
                        ('text', ''),
                        ('disabled', 'fg:#858585 italic')
                ]),
                instruction="(使用上下箭头键选择)",
                mouse_support=False
            ).ask()
            
            if target_branch == "返回上一步 (重新选择仓库)":
                # 保存当前选择状态，返回外层循环
                saved_states = final_states
                click.clear()
                break
            
            # 处理其他分支选择
            if target_branch == "其他 (手动输入)":
                target_branch = safe_input("请输入目标分支名称：")
                if target_branch is None:
                    continue
            
            # 验证目标分支
            if not target_branch:
                click.secho("目标分支不能为空。", fg='red')
                continue
                
            if source_branch == target_branch:
                click.secho("源分支和目标分支不能相同。", fg='red')
                click.pause(info="按任意键继续...")
                continue
            
            # 成功选择分支，跳出内层循环
            break
        
        # 如果选择了分支（不是返回），跳出外层循环
        if target_branch != "返回上一步 (重新选择仓库)":
            break
    
    title = f"Merge {source_branch} into {target_branch}"
    
    # 清屏并显示已选仓库列表
    click.clear()
    click.secho("\n准备创建合并请求，已选择的仓库：", fg='cyan', bold=True)
    click.echo("-" * 60)
    for i, repo in enumerate(selected_repos, 1):
        click.echo(f"{i}. {repo['name_with_namespace']}")
    click.echo("-" * 60)
    click.echo("")
    
    if not questionary.confirm(f"是否为以上 {len(selected_repos)} 个仓库创建合并请求 '{title}'？", default=True, auto_enter=False).ask():
        return

    click.echo("")
    for repo in selected_repos:
        try:
            result = api.create_merge_request(repo["id"], title, source_branch, target_branch)
            if result["success"]:
                msg = f"[OK] {repo['name_with_namespace']}: MR 创建成功。{result['url']}"
                if result.get("conflicts"):
                    click.secho(f"[WARN] {repo['name_with_namespace']}: 检测到冲突！{result['url']}", fg='yellow')
                else:
                    click.secho(msg, fg='green')
            else:
                click.secho(f"[FAIL] {repo['name_with_namespace']}: {result['message']}", fg='red')
        except Exception as e:
            click.secho(f"[ERROR] {repo['name_with_namespace']}: {e}", fg='red')

    click.pause(info="按任意键返回主菜单...")

def action_configure():
    config_path = get_config_path()
    try:
        load_config(config_path, initialize=True)
        click.secho("配置已更新。", fg='green')
    except Exception as e:
        click.secho(f"更新配置时出错: {e}", fg='red')
    click.pause(info="按任意键返回主菜单...")

def main():
    while True:
        try:
            print_header()
            
            # Load API client fresh each loop in case config changed
            api = get_api_client()
            
            choice = questionary.select(
                "请选择操作：",
                choices=[
                    questionary.Choice("1. 搜索分支 (Search)", value="search"),
                    questionary.Choice("2. 打标签 (Tag)", value="tag"),
                    questionary.Choice("3. 合并代码 (Merge)", value="merge"),
                    questionary.Choice("4. 配置设置 (Config)", value="config"),
                    questionary.Choice("5. 退出 (Exit)", value="exit"),
                ],
                style=questionary.Style([
                    ('qmark', 'fg:#673ab7 bold'),
                    ('question', 'bold'),
                    ('answer', 'fg:#f44336 bold'),
                    ('pointer', 'fg:#673ab7 bold'),
                    ('highlighted', 'fg:#4caf50 bold'),
                    ('selected', 'fg:#4caf50'),
                    ('separator', 'fg:#cc5454'),
                    ('instruction', ''),
                    ('text', ''),
                    ('disabled', 'fg:#858585 italic')
                ]),
                instruction="(使用上下箭头键选择)",
                mouse_support=False
            ).ask()
            
            if choice is None:
                break
            
            if choice == "exit":
                click.secho("再见！", fg='cyan')
                break

            # Action execution block with interrupt handling
            try:
                if choice == "search":
                    action_search_branch(api)
                elif choice == "tag":
                    action_tag_branch(api)
                elif choice == "merge":
                    action_merge_branch(api)
                elif choice == "config":
                    action_configure()
            except (KeyboardInterrupt, SystemExit):
                click.echo("")
                click.secho("[WARN] 操作已中断。", fg='yellow')
                click.pause(info="按任意键返回主菜单...")

        except (KeyboardInterrupt, SystemExit):
            # Ctrl+C at the main menu
            click.echo("")
            click.secho("再见！", fg='cyan')
            break

if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, SystemExit):
        click.echo("")
        click.secho("再见！", fg='cyan')
    except Exception as e:
        click.secho(f"\n发生错误: {e}", fg='red')
