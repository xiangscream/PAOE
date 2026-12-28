"""Synthetic, local fixtures for the optional desktop views. No account reads."""
import os
from pathlib import Path
from fixture import Demo, EXAMPLE

PACKAGES=Path(os.environ.get('DESKTOP_PLUGINS', Path(__file__).resolve().parents[2]/'plugins'))


def sample_asset(source, key, title, author, folder, use):
    return dict(platform=source,item_id=key,asset_id=source+':'+key,title=title,author=author,folder_name=folder,
                url='https://example.org/'+key,tags=['拍摄','分镜'],collected_at='2026-12-27T08:00:00+08:00',
                suggested_uses=[dict(label=use,reason='手选关联')] if use else [],
                exm_ref='Intake/2026-12-27-收藏与学习轨迹.md',derived=[],clip_count=0)


def topic(title,tag,status,who,detail):
    return dict(id=title,title=title,tags=[tag],status=status,source=who,summary=detail,date='2026-12-27')


class Plugins(Demo):
    def __init__(self):
        super().__init__()
        for kind,name,entry,slot in [('intake','收藏与路由','panel','rail'),('rsi','方法与演进','panel','rail'),
                                     ('guapi-corner','瓜皮信息角','widget','corner')]:
            key='paoe-'+kind
            self.plugins[key]=dict(id=key,name=name,version='0.5.1',description={
                'intake':'整理收藏、网页摘录和本地视频，按原件记录学习轨迹。',
                'rsi':'查阅工作流、技能和工具，把实际遇到的问题记到现有摩擦表。',
                'guapi-corner':'在画板角落查看待判断的线索和建议。'}[kind],
                frontend=entry+'.js',styles=[entry+'.css'],slots=[slot],enabled=True)
            for ext in ['.js','.css']:
                file=entry+ext
                self.plugin_files['plugins/'+key+'/'+file]=(PACKAGES/key/file).read_bytes()
        self.records=[
            topic('导览图的原文件不易找','画板与阅读','open','S003','从导览图切到阅读栏后，想直接去原文件夹查看同批素材。'),
            topic('两个人交了同一稿，批注分在两处','画板与阅读','resolved','S001','合读同一条路径后，原话只需留一次，两位作者仍能分别选择。'),
            topic('接手剪辑时不知道上次停在哪里','职责与交接','unknown','S004','片段有三版，交接中只写了文件名，没有标出确认过的时间点。'),
            topic('按标题搜不到上周录的环境声','查找与复用','open','S002','同一段录音在采集表里叫水流，在分镜里叫河滩。'),
            topic('切到小窗口再返回，阅读位置回到开头','画板与阅读','unknown','S005','回到展签校对清单时需要重新查找段落。')]
        self.assets=[sample_asset(*s) for s in [
            ('bilibili','BV1234567890','用环境声衔接两个远景镜头','阿澄的声音手记','声音采集','山谷来信'),
            ('xiaohongshu','sketch12','展签留白与视线高度','纸上小屋','我的收藏','春季影展'),
            ('youtube','scene203','清晨外景的机位调度','溪谷影像','网页摘录','山谷来信'),
            ('web','walk','纪录片的空间与时间','山野放映室','网页摘录',''),
            ('local','field','石桥清晨 · 现场收音','S003','本地视频','山谷来信')]]
        self.assets[0].update(derived_count=2,clip_count=1)
        self.assets[-1]['url']=str(EXAMPLE/'素材'/'石桥清晨.mp4')
        self.assets[-1]['original_ref']=self.assets[-1]['url']
        self.config=['11']
        self.need_login=False
        self.xhs_logged_in=False
        self.brief=dict(enabled_full_power=False,items=[
            dict(id='a',level='decision',title='石桥的镜头，留在开场还是第三幕？',
                 summary='你上次想保留清晨的水声。摄影补拍了邮车过桥的一段，现在可以和原稿对照。',focus_node='S001/T1',doc_ref='project:1101/Works/分镜.md',
                 suggested_reply='先把过桥的画面放在第三幕，开场只留水声。我想对照两版听一下。'),
            dict(id='b',level='milestone',title='声音采集表已补齐，可看第一版',summary='沿途三处环境声都标好了时间。',
                 focus_node='S003',doc_ref='',suggested_reply='把三处录音连续播放给我听一下。'),
            dict(id='c',level='blocker',title='一段素材还需要你确认使用范围',summary='请核对最终剪辑的授权范围。',focus_node='S004',doc_ref='',suggested_reply='我先看一眼这段素材。'),
            dict(id='d',level='pulse',title='收藏里新增了一段声音剪辑参考',summary='一份笔记，一条时间码摘录。',
                 doc_ref='plugin:paoe-intake/'+self.assets[0]['asset_id'],focus_node='',suggested_reply='先只放进参考，不用派任务。')])

    def overview(self):
        workflows=[dict(id=str(i),title=title,section=section,tags=tags.split(),status='retired' if i==4 else 'active')
                   for i,(title,section,tags) in enumerate([
                       ('从素材到镜头对照','影像','原片 构图 时间码'),('视频与图文收藏整理','收集','收藏 转写 取舍'),
                       ('交付前的页面走查','设计','画板 界面 交互'),('更新一周的项目进度','协作','周报 交接'),
                       ('旧版逐页导出','历史','放映 导出')])]
        skills=[dict(id=str(i),title=title,uses=16+i*5,uses_30d=i+1,projects=i+2,avg_value=4,last_used='2026-12-23',status='active')
                for i,title in enumerate(['按时间码提取镜头','精修阅读排版','核对文稿中的原话','离线打包与检查'])]
        tools=[dict(id=title,entry=title,maintainer='S003' if title=='FFmpeg' else 'S001',purpose=purpose,location='本机',environment='Windows',
                    status='2026-12-27 [实测原件](<file:///example/Media%20Lab/note.md>)。已用两个不同的机位对照过时间码。',io='输入文件和参数，输出处理记录')
               for title,purpose in [('FFmpeg','按时间截取音视频或导出关键帧'),('Obsidian CLI','读取已登记的笔记原件'),('PAOE CLI','从命令行查看团队和任务')]]
        clusters=[]
        for key in dict.fromkeys(r['tags'][0] for r in self.records):
            rows=[r for r in self.records if key in r['tags']]
            clusters.append(dict(theme=key,count=len(rows),items=rows))
        counts={s+'_count':sum(r['status']==s for r in self.records) for s in ['open','resolved','unknown']}
        return dict(workflows=workflows,skills=skills,tools=tools,
            rsi_summary=dict(active_workflows=4,active_skills=4,retired_methods=1),
            frictions=dict(total=len(self.records),items=self.records,clusters=clusters,**counts))

    def plugin(self,key,route,query,data):
        if key=='paoe-guapi-corner' and route=='brief':
            self.brief.update(data)
            return self.brief
        if key=='paoe-rsi':
            if route=='overview':return self.overview()
            if route=='doc':
                if query['kind'][0]=='tool':
                    tool=next(t for t in self.overview()['tools'] if t['id']==query['id'][0])
                    line='| '+' | '.join(tool[k] for k in ['id','purpose','location','entry','io','environment','maintainer','status'])+' |'
                    return dict(path='工作区 / System / TOOL-CATALOG.md',title=tool['id'],text=line)
                return dict(path='方法库 / 影像 / 镜头对照.md',title=query['id'][0],
                            text='## 准备原片\n\n保留原始文件，按同一段时间码对齐画面。\n\n## 对照镜头\n\n- 找到人物进入画面的第一帧。\n- 看清晨的阴影是否影响主体。\n\n> 把能改变取舍的两帧并排放好。')
            if route=='friction':
                item=topic(data['title'],'画板与阅读','open','Human',data['detail'])
                self.records.insert(0,item)
                return dict(entry=item)
        if key=='paoe-intake':
            if route=='state':
                return dict(assets_root=str(EXAMPLE/'Assets'),projects=self.projects,items=self.assets,
                            accounts=dict(bilibili=dict(logged_in=not self.need_login,user='山野影像',selected_folders=self.config),
                                          xiaohongshu=dict(logged_in=self.xhs_logged_in)))
            if route=='login':return dict(launched=True,message='请在专用窗口完成登录。')
            if route=='xiaohongshu/confirm':
                self.xhs_logged_in=True
                return dict(platform='xiaohongshu',logged_in=True,needs_login=False,message='已登录')
            if route=='sync':
                if data['platform']=='xiaohongshu' and self.need_login:self.xhs_logged_in=False
                return dict(platform=data['platform'],added=0,skipped=2,needs_login=self.need_login,
                            message='请先在专用窗口登录。')
            if route=='bilibili/folders':return dict(folders=[dict(id=str(key),title=title,media_count=count,selected=str(key) in self.config)
                   for key,title,count in [(11,'声音采集',23),(12,'外景与运镜',8),(14,'吃的',14),('toview','稍后再看',None)]])
            if route=='config':self.config=data['bilibili_folders'];return {}
            if route=='refresh-video':
                item=next(i for i in self.assets if i['asset_id']==data['asset_ids'][0])
                item.update(video_status='ready',video_file='derived/video.mp4')
                return {}
            if route=='hydrate':
                ids=data['asset_ids']
                complete=ids[:1] if self.need_login else ids
                for item in self.assets:
                    if item['asset_id'] in complete:
                        item.update(intake_stage='archived',exm_ref='Intake/学习记录.md')
                return dict(promoted=len(complete),promoted_ids=complete,pending_ids=ids[len(complete):],
                            needs_login=self.need_login,message='请先在专用窗口登录。',warnings=[])
            if route=='folder':return {}
            if route=='extension-pair':return dict(pairing_uri='paoe-clipper://127.0.0.1:18421/fixture')
            if route=='add':
                item=sample_asset('web','manual',data['title'],'','网页摘录','')
                self.assets.insert(0,item)
                return dict(item=item,added=1,skipped=0,excerpt_added=False,routed=data['route_to_guapi'])
            if route=='item':
                item=next(i for i in self.assets if i['asset_id']==query['asset_id'][0])
                clips=[dict(url='https://example.org/video?p=2&t=57',timestamp_sec=57,part=2,note='桥下的水声先入，接着切画面。')]
                if item['platform']=='local':
                    clips=[dict(url=Path(item['url']).as_uri()+'#t=7',timestamp_sec=7,note='河堤风声')]
                return dict(item=dict(item,clips=clips),asset_dir='工作区 / Assets / intake / '+item['platform']+' / '+item['item_id'],
                    note='## 原件身份与覆盖实证\n\n已保存原页与时间码摘录。\n\n## 上下因果链与取舍权衡\n\n先听到河水再见到石桥，两个远景之间便有了共同线索。',derived=['derived/720p.mp4','derived/字幕.srt'])
        raise ValueError(route)
