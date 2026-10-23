import urllib.request
import urllib.parse

def search_arxiv(query:str, start: int = 0, max_results=50):
    """
    Takes a search query string and returns the arXiv API results in XML format.
    """
    query = query.replace('"', "%22")  # Replace double quotes with '%22', which is the URL-encoded representation of a double quote
    safe_query = '+AND+'.join('all:' + word for word in query.split())  # Use 'AND' to ensure all terms are included in the search
    print(f"Searching arXiv for: {safe_query}")
    
    # Construct the API URL
    # 'all' searches titles, abstracts, and authors
    url = f'http://export.arxiv.org/api/query?search_query={safe_query}&start={start}&max_results={max_results}&sortBy=submittedDate&sortOrder=descending'
    
    try:
        with urllib.request.urlopen(url) as response:
            return response.read().decode('utf-8')
    except Exception as e:
        return f"Error fetching data: {e}"


import xml.etree.ElementTree as ET
import json

def extract_total_results(xml_file_path):
    # Parse the XML file
    tree = ET.parse(xml_file_path)
    root = tree.getroot()

    # Define the opensearch namespace used in the XML
    ns = {'opensearch': 'http://a9.com/-/spec/opensearch/1.1/'}

    # Find the totalResults element using the namespace
    total_results_elem = root.find('opensearch:totalResults', ns)

    if total_results_elem is not None:
        total_results = int(total_results_elem.text)
        print(f"Total Results: {total_results}")
        return total_results
    else:
        print("Could not find the opensearch:totalResults field.")
        return None

def convert_arxiv_xml_to_json(xml_file_path):
    # Parse the XML file
    tree = ET.parse(xml_file_path)
    root = tree.getroot()

    # The arXiv API uses the Atom namespace by default
    ns = {'atom': 'http://www.w3.org/2005/Atom'}

    papers = []

    # Iterate through each 'entry' (paper) in the feed
    for entry in root.findall('atom:entry', ns):
        # Extract title and summary, stripping any excess whitespace
        title_elem = entry.find('atom:title', ns)
        title = title_elem.text.strip() if title_elem is not None else ""
        
        summary_elem = entry.find('atom:summary', ns)
        summary = summary_elem.text.strip() if summary_elem is not None else ""
        
        published_elem = entry.find('atom:published', ns)
        published = published_elem.text if published_elem is not None else ""
        
        # Extract all authors
        authors = []
        for author in entry.findall('atom:author', ns):
            name_elem = author.find('atom:name', ns)
            if name_elem is not None and name_elem.text:
                authors.append(name_elem.text)
        
        # Extract the primary alternate link (typically the abstract page)
        link = ""
        for link_elem in entry.findall('atom:link', ns):
            if link_elem.get('type') == 'text/html' or link_elem.get('rel') == 'alternate':
                link = link_elem.get('href')
                break

        # Compile the extracted data into a dictionary
        paper_data = {
            'title': title,
            'authors': authors,
            'published': published,
            'summary': summary,
            'link': link
        }
        papers.append(paper_data)

    # # Write the list of dictionaries to a JSON file
    # with open(json_file_path, 'w', encoding='utf-8') as json_file:
    #     json.dump(papers, json_file, indent=4, ensure_ascii=False)
        
    print(f"Successfully converted {len(papers)} entries to JSON format.")
    return papers

def comprehensive_search(query:str, batch_size: int = 50):
    start = 0
    papers = []
    total_results = 1  # Initialize to a non-zero value to enter the loop
    while start < total_results:
        xml_data = search_arxiv(query, start=start, max_results=batch_size)
        with open('temp_arxiv_results.xml', 'w', encoding='utf-8') as f:
            f.write(xml_data)
        total_results = extract_total_results('temp_arxiv_results.xml')
        papers.extend(convert_arxiv_xml_to_json('temp_arxiv_results.xml'))
        start += batch_size
    return papers

import openai

# For each paper in papers, we can use the OpenAI API to judge if the paper is relevant to our survey topic

def is_paper_relevant(paper_title, paper_abstract, user_interest):
    client = openai.OpenAI()  # Initialize the OpenAI client
    
    response = client.chat.completions.create(
        model="gpt-5-nano",  # Use the appropriate engine
        messages=[
            {"role": "system", "content": "You are an expert researcher in the field of AI and machine learning, tasked with determining the relevance of academic papers to a specific user interest."},
            {"role": "user", "content": f"Given the following paper title and summary, determine if it is relevant to the user interest: '{user_interest}'.\n\nTitle: {paper_title}\nAbstract: {paper_abstract}\n\nIs this paper relevant to the user interest? Answer with 'Yes' or 'No'."}
        ]
    )
    
    answer = response.choices[0].message.content.strip()
    return 'yes' in answer.lower(), answer

from tqdm import tqdm
def collect_by_query_and_judge_relevance(queries:list[str], user_interest:str, batch_size: int = 50):
    papers = []
    for query in queries:
        papers.extend(comprehensive_search(query, batch_size=batch_size))
    title2paper = {paper['title']: paper for paper in papers}
    papers = list(title2paper.values())  # Remove duplicates based on title
    paper_collection = []
    for paper in tqdm(papers, desc=f"Processing papers"):
        is_relevant, relevance_reason = is_paper_relevant(paper['title'], paper['summary'], user_interest)
        paper_collection.append({
            "paper": paper,
            "relevant": is_relevant,
            "explanation": relevance_reason
        })
    return paper_collection

from semanticscholar import SemanticScholar
from semanticscholar.Paper import Paper
from semanticscholar.PaginatedResults import PaginatedResults

def collect_citations_and_judge_relevance(paper_ids: list[str], user_interest: str):
    sch = SemanticScholar()
    citations = list[Paper]()
    for paper_id in paper_ids:
        paper = sch.get_paper(paper_id)
        print(paper.title)
        print(paper.citationCount)
        citations.extend(paper.citations)
        
    title2citation = {citation.title: citation for citation in citations}
    citations = list(title2citation.values())  # Remove duplicates based on title
    
    paper_collection = []
    for citation in tqdm(citations, desc=f"Processing citations"):
        is_relevant, relevance_reason = is_paper_relevant(citation.title, citation.abstract, user_interest)
        paper_collection.append({
            "paper": citation,
            "relevant": is_relevant,
            "explanation": relevance_reason
        })
    return paper_collection

def collect_by_query_and_judge_relevance_via_semanticscholar(queries:list[str], user_interest:str, year: str = '2024-', nlp_specific: bool = True):
    sch = SemanticScholar(api_key='s2k-nQsSpdFnFH91S95qqupSrNCkMkUjtTjm2hbgQ095')
    venue = [
        'Conference on Empirical Methods in Natural Language Processing',
        'Annual Meeting of the Association for Computational Linguistics',
        'AAAI Conference on Artificial Intelligence',
        'International Conference on Learning Representations',
        'International Conference on Machine Learning',
        'Neural Information Processing Systems',
        'North American Chapter of the Association for Computational Linguistics'
    ]
    if not nlp_specific:
        venue.append('arXiv.org')
        
    papers = list[Paper]()
    for query in queries:
        page:PaginatedResults = sch.search_paper(
            query=query,
            year=year,
            venue=venue,
            fields_of_study=['Computer Science'],
        )
        papers.extend(page)
        
    title2paper = {paper.title: paper for paper in papers}
    papers = list(title2paper.values())  # Remove duplicates based on title
    
    paper_collection = []
    for paper in tqdm(papers, desc=f"Processing papers"):
        is_relevant, relevance_reason = is_paper_relevant(paper.title, paper.abstract, user_interest)
        paper_collection.append({
            "paper": paper,
            "relevant": is_relevant,
            "explanation": relevance_reason
        })
    return paper_collection

def get_original_url(doi):
    # 官方DOI解析前缀
    doi_url = f"https://doi.org/{doi}"
    
    try:
        req = urllib.request.Request(doi_url)
        # 模拟浏览器请求
        req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
        
        with urllib.request.urlopen(req) as response:
            # 获取重定向后的真实文章链接
            final_url = response.geturl()
            return final_url
    except Exception as e:
        return f"查询失败: {e}"