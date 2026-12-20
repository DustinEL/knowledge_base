from pathlib import Path
import shutil
import sys
import time
import zipfile

import requests

from app.core.logger import logger
from app.import_process.agent.state import ImportGraphState
from app.utils.task_utils import add_done_task, add_running_task
from app.utils.path_util import PROJECT_ROOT
from app.conf.mineru_config import mineru_config

"""
    node_pdf_to_md
        参数:state [is_pdf_read_enabled=True | pdf_path= xxx.pdf |local_dir=output]
        返回值:state [md_path=地址 | md_content=内容]
        1.日志和任务状态
        2.validate_convert_paths路径校验
        3.upload_and_poll minerU的定义
        4.download_and_extract 下载和解压
        5.日志和任务状态 return state
    validate_convert_paths
        参数:state pdf_path = xxx.pdf   local_dir = output
        返回:pdf_path_obj Path,local_dir_obj Path
        1.非空校验
        2.文件校验 pdf_path_obj 没有，抛异常 local_dir_obj 没有，手动给与
        3.返回完成可用的Path对象
    upload_and_poll
        参数:pdf对应Path pdf_path_obj
        返回:str zip url地址
        1.进行申请，获取要上传文件的地址
        2.进行文件上传session | requests.put
        3.轮询返回结果 zip_url (确定一个最大等待时间 1页pdf 1s 间隔时间 3s 错误码 500系列能容忍)
        4.返回地址
    download_and_extract
        参数:zip_url ,out_dir_obj,原文件名 path.stem
        返回:解压后的.md的str地址
        1.zip下载 get   output/stem_result.zip
        2.检查解压的文件夹地址 output/stem
        3.检查解压的文件夹进行防重复问题
        4.进行解压 zipFile  extractall(解压的目标文件夹)
        5.考虑文件名字 原文件名 还是full 还是其他
        6.重命名处理
        7.路径转成字符串 获取绝对路径最终返回

"""

def validate_convert_paths(state: ImportGraphState):
    """
    进行路径校验: pdf_path失效 直接异常处理
                loacl_fir 没有,给与异常值
    """
    logger.debug(">>> [validate_convert_paths]在md转pdf下,开始进行文件格式校验!]")
    pdf_path = state['pdf_path']
    local_dir = state['local_dir']
    #常规的非空校验(站在字符串的角度)
    if not pdf_path:
        logger.error(f"{validate_convert_paths}检查发现没有输入文件,无法继续解析！")    
        raise ValueError(f"{validate_convert_paths}检查发现没有输入文件,无法继续解析！")
    if not local_dir:
        #给与一个输出的默认值
        local_dir = PROJECT_ROOT / "output"
        logger.info(f"{validate_convert_paths}检查发现local_dir没有赋值,给与默认值: {local_dir}") 

    #进行文件存在校验
    pdf_path_obj = Path(pdf_path)
    local_dir_obj = Path(local_dir)

    if not pdf_path_obj.exists():
        logger.error(f"{validate_convert_paths}检查发现输入文件 {pdf_path_obj} 不存在,无法继续解析！")    
        raise FileNotFoundError(f"{validate_convert_paths}检查发现输入文件 {pdf_path_obj} 不存在,无法继续解析！")
    if not local_dir_obj.exists():
        logger.error(f"{validate_convert_paths}检查发现输出文件夹 {local_dir_obj} 不存在,主动创建对应的文件夹!!")    
        local_dir_obj.mkdir(parents=True, exist_ok=True)

    return pdf_path_obj,local_dir_obj

def upload_and_poll(pdf_path_obj: Path) -> str:
    """
    将pdf文件使用minerU解析,并将获取md对应的下载地址!!!
    :param: pdf_path_obj :要上传解析pdf文件的path对象
    :return: str->url,minerU解析后md文件zip压缩包的url下载地址
    """
    #1.申请上传解析的地址
    #前置准备和参数,url | api | token | 准备固定格式的请求头
    token = mineru_config.api_key
    url = f"{mineru_config.base_url}/file-urls/batch"
    header = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}"
    }
    data = {
        "files": [
            {"name":f"{pdf_path_obj.name}"}
            ],
            "model_version":"vlm"
    }
    response = requests.post(url,headers=header,json=data)

    #结果处理 请求http状态码不是200 或者 返回结果的状态码不是0 请求失败！
    if response.status_code !=200 or response.json()['code'] !=0:
        logger.error(f"[upload_and_poll]请求minerU解析接口失败, 请检查输入文件路径是否正确!!")
        raise RuntimeError(f"[upload_and_poll]请求minerU解析接口失败, 请检查输入文件路径是否正确!!")
    uploaded_url = response.json()['data']['file_urls'][0] #上这个地址上传文件
    batch_id = response.json()['data']['batch_id']  #处理id,后续根据这个id获取结果!

    # 2.将文件上传到对应的解析地址
    # 使用Put请求 将pdf_path_obj 文件传输到uploaded_url地址即可
    #注： 不能直接使用put！可能报错  原因：电脑开了代理，put的请求头，增加了一些额外的参数头！将文件真的转存到第三方的文件存储服务器
    #文件存储服务器检查都比较严格 拒绝存储 报错！ get post 宽进宽出 put 严进严出
    http_session = requests.Session()
    http_session.trust_env = False #1.禁止走代理 2.复用请求对象

    try:
        # 读取文件内容
        with open(pdf_path_obj,'rb') as f:
            file_data = f.read()
        # 上传文件
        upload_response = http_session.put(uploaded_url,data=file_data)

        if upload_response.status_code != 200:
            logger.error(f"[upload_and_poll]上传文件到minerU解析接口失败, 请检查输入文件路径是否正确!!")
            raise RuntimeError(f"[upload_and_poll]上传文件到minerU解析接口失败, 请检查输入文件路径是否正确!!")
    except Exception as e:
        logger.error(f"[upload_and_poll]上传文件到minerU解析接口失败, 请检查输入文件路径是否正确!!")
        raise RuntimeError(f"[upload_and_poll]上传文件到minerU解析接口失败, 请检查输入文件路径是否正确!!")
    finally:
        http_session.close()

    # 3.轮询获取解析结果
    #循环获取! 确保获取结果。再向后执行！
    #设计一个循环，3秒获取一次！最多等待10分钟600 -> 600页的pdf
    url = f"{mineru_config.base_url}/extract-results/batch/{batch_id}"
    timeout_seconds = 600  #1s -> 1页pdf
    poll_interval = 3 #间隔时间是3s
    start_time = time.time()  #进入的起始时间

    while True:
        #3.1 超时判断 不能站在第一次思考! 站在全局的角度
        if time.time() - start_time > timeout_seconds:
            logger.error(f"[upload_and_poll]等待解析结果超时, 请检查输入文件路径是否正确!!")
            raise TimeoutError(f"[upload_and_poll]等待解析结果超时, 请检查输入文件路径是否正确!!")
        
        #3.2 向指定url地址获取本次解析结果
        res = requests.get(url,headers=header)
        
        #3.3 解析结果判断和获取zip_url
        if res.status_code != 200: 
            #第一原则给机会 第二原则抛异常
            #5xx系列报错给与机会，直到timeout
            #http的状态码 1xx 2xx 3xx 4xx 偏客户端  [5xx]服务端
            if 500 <= res.status_code < 600:
                time.sleep(poll_interval)
                continue
            raise RuntimeError(f"[upload_and_poll]请求minerU解析接口失败, 返回的状态码{res.status_code}!!")

        json_data = res.json() #获取本次结果
        if json_data['code'] != 0:
            #不等于0 token失效了或参数异常
            raise RuntimeError(f"[upload_and_poll]请求minerU解析接口失败, 返回的错误:{json_data['code']}信息{json_data['msg']}!!")

        #判断下解析状态
        extract_result = json_data['data']['extract_result'][0]
        if extract_result['state'] == 'done':
            #解析完成可以获取结果
            full_zip_url = extract_result['full_zip_url']
            logger.info(f"已经完成pdf的解析, 耗时:{time.time() - start_time}s,解析结果:{full_zip_url}")
            return full_zip_url
        else:
            #还没有解析完成
            time.sleep(poll_interval)


def download_and_extract(zip_url: str,local_dir_obj: Path,stem: str) -> str:
    """
    下载指定的md.zip文件,并且解压,返回解压后的md文件的地址!
    :param zip_url:要下载的地址
    :param local_dir_obj:存储的文件夹
    :param file_name:pdf的文件名字
    :return: 返回md文件的地址
    """
    #1.下载zip文件response响应体
    response = requests.get(zip_url)
    if response.status_code != 200:
        logger.error(f"[download_and_extract]下载zip文件失败, 请检查输入文件路径是否正确!!")
        raise RuntimeError(f"[download_and_extract]下载zip文件失败, 请检查输入文件路径是否正确!!")

    #2.将响应体的zip文件保存到本地
    #保存文件 output / stem文件名 / 文件名_result.zip
    zip_save_path = local_dir_obj  / f"{stem}_result.zip"
    with open(zip_save_path,'wb') as f:
        #response.content 响应体中的数据
        f.write(response.content)
    logger.info(f"[download_and_extract]下载zip文件成功, 保存路径:{zip_save_path}")

    #3.清空下旧目录(将上一次处理的文件目录进行删除)
    extract_target_dir = local_dir_obj / stem
    #清空文件夹内容, 因为两次解压的文件数量可能不一样,会保留旧数据
    if extract_target_dir.exists():
        #递归进行目录内容删除/本身也会被删除
        shutil.rmtree(extract_target_dir)
    #创建一个新的目录
    extract_target_dir.mkdir(parents=True, exist_ok=True)

    #4.进行zip文件的解压工作
    #python zip解压工具 zipfile进行zip压缩和解压
    #zipfile处理zip文件的模块
    # zipfile.ZipFile(zip_save_path,'r') as zip_file_object 创建一个zip文件对象,智能读取，解压
    with zipfile.ZipFile(zip_save_path,'r') as zip_file_object:
        #调用对象的解压方法进行解压即可 参数: 解压的目标文件夹  output/stem文件名
        zip_file_object.extractall(extract_target_dir)

    #5.返回md文件的地址
    #解压后的文件的文件名 可能较 文件.md 也可能叫full.md
    md_file_list = list(extract_target_dir.rglob("*.md")) 
    if not md_file_list:
        logger.error(f"[download_and_extract]解压后的文件夹中没有md文件, 请检查输入文件路径是否正确!!")
        raise RuntimeError(f"[download_and_extract]解压后的文件夹中没有md文件, 请检查输入文件路径是否正确!!")
   
    target_md_file = None #存储最终的md文件

    #检查有没有原文件名的md
    for md_file in md_file_list:
        if md_file.name == stem + ".md":
            target_md_file = md_file
            break

    #检查有没有叫full.md(第一次没有找到，才到full)
    if not target_md_file:
        for md_file in md_file_list:
            if md_file.name.lower() == "full.md":
                target_md_file = md_file
                break    

    #实在没有就获取第一个
    if not target_md_file:
        target_md_file = md_file_list[0]

    #md文件名 原始.md full.md 不知道.md
    #统一改成  原文件名(stem).md
    #不是原名字的时候，我才重命名
    if target_md_file.stem != stem:
        #重命名文件
        #target_md_file.with_name(f"{stem}.md") 修改path对象 (不涉及文件操作) 返回的是修改后的path对象
        #target_md_file.rename(target_md_file.with_name(f"{stem}.md")) 修改磁盘中的文件名称  return 新的路径path
        target_md_file = target_md_file.rename(target_md_file.with_name(f"{stem}.md"))

    #最终的md文件获取绝对路径,并且返回字符串类型
    final_md_str_path = str(target_md_file.resolve())
    logger.info(f"[download_and_extract]完成md解压, 最终路径:{final_md_str_path}")
    return final_md_str_path
    
def node_pdf_to_md(state: ImportGraphState) -> ImportGraphState:
    """
    节点: PDF转Markdown (node_pdf_to_md)
    为什么叫这个名字: 核心任务是将 PDF 非结构化数据转换为 Markdown 结构化数据。
    未来要实现:
        1.进入的日志和任务状态的配置
        2.进行参数校验 (local_dir ->给与默认值  | local_file_path 完成字面意思的校验 ->深入校验 校验的文件是否真的存在)
        3.调用MinerU进行pdf解析(local_file_path) 返回一个下载文件的地址 xx.zip url地址
        4.下载zip包,并且解压和提取 (local_dir)
        5.把md_path地址进行赋值,读取md的文件内容 md_content赋值(文本内容)
        6.结束的日志和任务状态的配置
        容错率处理!! try异常处理
    """
    # 1.进入的日志和任务状态的配置
    function_name = sys._getframe().f_code.co_name
    logger.info(f">>> [{function_name}]开始执行了: 现在的状态为: {state}")
    add_running_task(state["task_id"], function_name)

    try:
        # 2.进行参数校验 (local_dir ->给与默认值  | local_file_path 完成字面意思的校验 ->深入校验 校验的文件是否真的存在)
        #参数: state local_file_path | local_dir
        #返回, 校验后的文件和输出文件夹 Path对象
        pdf_path_obj,local_dir_obj = validate_convert_paths(state)

        #3.调用MinerU进行pdf解析(local_file_path) 返回一个下载文件的地址 xx.zip url地址
        #参数,要解析的pdf文件路径 返回值 要下载的zip文件路径
        zip_url = upload_and_poll(pdf_path_obj)

        #4.下载zip包,并且解压和提取 (local_dir)
        #参数。1.要下载的地址 2.local_dir_obj 解压的文件夹 3.文件名
        #返回值:解压后md文件的真实路径
        md_path = download_and_extract(zip_url,local_dir_obj,pdf_path_obj.stem)

        #5.把md_path地址进行赋值,读取md的文件内容 md_content赋值(文本内容)
        #更新数据
        state['md_path'] = md_path
        state['local_dir'] = str(local_dir_obj)
        #md的内容读取,配置给md_content
        with open(md_path,'r',encoding='utf-8') as f:
            state['md_content'] = f.read()  
        
    except Exception as e:
        #处理异常
        logger.error(f">>> [{function_name}]使用minerU解析发生了异常,异常信息为: {e}")
        raise  #终止工作流
    finally:
        #6.结束的日志和任务状态的配置
        logger.info(f">>> [{function_name}]结束执行了: 现在的状态为: {state}")
        add_done_task(state["task_id"], function_name)

    return state