import requests
import urllib.parse
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

# Import from local modules
from config_manager import load_config, get_config_path

class GitLabAPIError(Exception):
    """Custom exception for GitLab API errors."""
    def __init__(self, message, status_code=None, response_json=None):
        self.message = message
        self.status_code = status_code
        self.response_json = response_json
        super().__init__(f"GitLab API Error ({status_code}): {message}")

class GitLabAPI:
    def __init__(self, gitlab_url: str, access_token: str):
        self.gitlab_url = gitlab_url
        self.api_base_url = f"{gitlab_url}/api/v4"
        self.headers = {
            "PRIVATE-TOKEN": access_token,
            "Content-Type": "application/json"
        }
        self.timeout = 20 # Increased timeout for potentially slower operations

    def _request(self, method: str, endpoint: str, params: Optional[Dict[str, Any]] = None, json_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Internal helper for making API requests with retry logic."""
        url = f"{self.api_base_url}/{endpoint.lstrip('/')}"
        max_retries = 3
        retry_delay = 2

        for attempt in range(max_retries + 1):
            try:
                response = requests.request(
                    method,
                    url,
                    headers=self.headers,
                    params=params,
                    json=json_data,
                    timeout=self.timeout
                )
                
                # Check for 502/503/504 errors specifically to retry
                if response.status_code in [502, 503, 504]:
                    if attempt < max_retries:
                        print(f"Server returned {response.status_code}. Retrying in {retry_delay}s... (Attempt {attempt + 1}/{max_retries})")
                        time.sleep(retry_delay)
                        continue
                    else:
                        response.raise_for_status()

                response.raise_for_status() # Raise HTTPError for other bad responses (4xx or other 5xx)

                # Handle cases where response might be empty or not JSON
                if response.status_code == 204: # No Content
                    return {}
                if 'application/json' in response.headers.get('Content-Type', ''):
                    return response.json()
                else:
                    return {"raw_content": response.text}

            except requests.exceptions.Timeout:
                if attempt < max_retries:
                    print(f"Request timed out. Retrying in {retry_delay}s... (Attempt {attempt + 1}/{max_retries})")
                    time.sleep(retry_delay)
                    continue
                raise GitLabAPIError("Request timed out.", status_code=None)
            except requests.exceptions.ConnectionError:
                raise GitLabAPIError(f"Could not connect to GitLab at {self.gitlab_url}. Please check your URL and network connection.", status_code=None)
            except requests.exceptions.HTTPError as e:
                status_code = e.response.status_code
                response_json = None
                try:
                    response_json = e.response.json()
                    # GitLab API often returns errors in a structured format
                    if isinstance(response_json, dict):
                        if "message" in response_json:
                            # General message field
                            message = response_json["message"]
                            if isinstance(message, dict): # Sometimes 'message' is a dict of errors
                                error_details = []
                                for key, val in message.items():
                                    if isinstance(val, list):
                                        error_details.append(f"{key}: {', '.join(map(str, val))}")
                                    else:
                                        error_details.append(f"{key}: {val}")
                                message = "; ".join(error_details)
                            raise GitLabAPIError(message, status_code, response_json)
                        elif "errors" in response_json:
                            # Alternative error structure
                            error_messages = []
                            for key, val in response_json["errors"].items():
                                if isinstance(val, list):
                                    error_messages.append(f"{key}: {', '.join(map(str, val))}")
                                else:
                                    error_messages.append(f"{key}: {val}")
                            raise GitLabAPIError(", ".join(error_messages), status_code, response_json)
                    else: # If response_json is not a dict, try to present it as is
                         raise GitLabAPIError(f"Received non-JSON error response: {response_json}", status_code, response_json)

                except ValueError: # If response is not JSON
                    raise GitLabAPIError(f"HTTP error: {e.response.status_code} {e.response.reason}", status_code, response_json)
                except Exception as internal_e: # Catch any unexpected issues during error parsing
                     raise GitLabAPIError(f"HTTP error: {e.response.status_code} {e.response.reason}. Parsing error: {internal_e}", status_code, response_json)
            except Exception as e:
                if isinstance(e, GitLabAPIError):
                    raise e
                raise GitLabAPIError(f"An unexpected error occurred: {e}", status_code=None)


    def get_projects(self, per_page: int = 100) -> List[Dict[str, Any]]:
        """Fetches all projects accessible by the token."""
        all_projects = []
        page = 1
        while True:
            params = {'per_page': per_page, 'page': page, 'simple': True}
            try:
                projects_page = self._request('GET', '/projects', params=params)
                if not projects_page: # If API returns empty list or empty dict for some reason
                    break
                all_projects.extend(projects_page)
                
                if len(projects_page) < per_page:
                    break
                page += 1
            except GitLabAPIError as e:
                print(f"Error fetching projects page {page}: {e}")
                # Decide whether to stop or continue. Stopping is safer.
                raise
            except Exception as e:
                print(f"Unexpected error fetching projects page {page}: {e}")
                raise
        return all_projects

    def get_projects_by_keyword(self, keyword: str, per_page: int = 100) -> List[Dict[str, Any]]:
        """Fetches projects filtered by keyword in project name.
        
        Args:
            keyword: Search keyword for project name. If empty, returns all projects.
            per_page: Number of projects per page.
            
        Returns:
            List of projects matching the keyword.
        """
        if not keyword or not keyword.strip():
            # If no keyword, return all projects
            return self.get_projects(per_page)
        
        all_projects = []
        page = 1
        search_term = keyword.strip()
        
        while True:
            params = {
                'per_page': per_page, 
                'page': page, 
                'simple': True,
                'search': search_term
            }
            try:
                projects_page = self._request('GET', '/projects', params=params)
                if not projects_page:
                    break
                all_projects.extend(projects_page)
                
                if len(projects_page) < per_page:
                    break
                page += 1
            except GitLabAPIError as e:
                print(f"Error fetching projects by keyword '{search_term}' page {page}: {e}")
                raise
            except Exception as e:
                print(f"Unexpected error fetching projects by keyword page {page}: {e}")
                raise
        
        return all_projects

    def check_branch_exists(self, project_id: int, branch_name: str) -> bool:
        """Checks if a branch exists in a given project."""
        endpoint = f"/projects/{project_id}/repository/branches"
        params = {'search': branch_name}
        try:
            branches = self._request('GET', endpoint, params=params)
            for branch in branches:
                if branch.get('name') == branch_name:
                    return True
            return False
        except GitLabAPIError as e:
            if e.status_code == 404:
                return False
            # For other errors, re-raise
            # print(f"Error checking branch '{branch_name}' in project {project_id}: {e}")
            return False # Fail gracefully for branch checks to allow scanning to continue
        except Exception:
            return False

    def create_tag(self, project_id: int, tag_name: str, ref_branch: str) -> Dict[str, Any]:
        """Creates a tag in a project from a specific reference branch."""
        endpoint = f"/projects/{project_id}/repository/tags"
        json_data = {
            "tag_name": tag_name,
            "ref": ref_branch,
        }
        try:
            result = self._request('POST', endpoint, json_data=json_data)
            return {"success": True, "message": f"Tag '{tag_name}' created successfully.", "url": None, "project_name": None, "status_code": 201}
        except GitLabAPIError as e:
            error_msg = f"Failed to create tag '{tag_name}' from '{ref_branch}'. Reason: {e.message}"
            return {"success": False, "message": error_msg, "url": None, "project_name": None, "status_code": e.status_code, "response_json": e.response_json}
        except Exception as e:
            error_msg = f"An unexpected error occurred while creating tag '{tag_name}': {e}"
            return {"success": False, "message": error_msg, "url": None, "project_name": None, "status_code": None, "response_json": None}

    def create_merge_request(self, project_id: int, title: str, source_branch: str, target_branch: str) -> Dict[str, Any]:
        """Creates a merge request from source_branch to target_branch."""
        endpoint = f"/projects/{project_id}/merge_requests"
        json_data = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": title,
        }
        try:
            result = self._request('POST', endpoint, json_data=json_data)
            mr_url = result.get("web_url")
            status = result.get("state", "opened") # Default to opened if state not explicit
            conflicts = result.get("conflicts_with_base", False) # Check for direct conflict indicator

            message = f"MR created successfully. URL: {mr_url}"
            if conflicts:
                message = f"MR created, but conflicts detected. URL: {mr_url}"
            elif status != "opened":
                 message = f"MR created with state '{status}'. URL: {mr_url}"

            return {"success": True, "message": message, "url": mr_url, "project_name": None, "status_code": 201, "conflicts": conflicts, "state": status}

        except GitLabAPIError as e:
            error_msg = f"Failed to create MR. Reason: {e.message}"
            mr_url = None # No MR URL if creation failed
            return {"success": False, "message": error_msg, "url": mr_url, "project_name": None, "status_code": e.status_code, "response_json": e.response_json}
        except Exception as e:
            error_msg = f"An unexpected error occurred during MR creation: {e}"
            return {"success": False, "message": error_msg, "url": None, "project_name": None, "status_code": None, "response_json": None}
