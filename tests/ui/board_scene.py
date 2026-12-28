"""Offline film-workshop scene. The 24 members, 54 works and links are fictional."""

# Each tuple holds a staff number, role, current task, next step, and two
# or three results. No real project files, layout or contact data are used.
ROLES = [
    (1,'项目统筹','确认山谷外景拍摄计划','看完林场和邮局的回复，定好出发日期。','拍摄计划','进度日历','会勘记录'),
    (31,'美术指导','确定主场景的色彩','比较阴天和清晨的墙面色样。','场景色谱','材质参考','置景清单'),
    (80,'联络','安排山城采访','确认邮递员和站长的到场时段。','采访日程','接待分工','联络简报'),
    (10,'制片','复核外景日程和成本','按两组人马核算车辆、餐费和交通。','通告单','费用估算','人员名单'),
    (35,'导演','调整河岸的镜头顺序','用邮车驶过老桥的声音串起两个场景。','分镜脚本','场记要点','拍摄路线'),
    (9,'摄影','找出日出前的机位','对照河面反光，标出备用位置。','机位地图','晨光测试','镜头清单'),
    (52,'编剧','梳理人物关系','第二场补一段信件从何而来的线索。','剧本二稿','人物小传'),
    (3,'声音设计','录制河谷环境声','补录石桥水声和邮车由远及近的变化。','现场录音表','声音样本'),
    (29,'剪辑','整理第一版粗剪','先把站台的对白和同期声对上。','剪辑顺序','素材索引'),
    (69,'场务','复查候场区','确认人行桥附近的车辆停放位置。','现场平面图','转场安排'),
    (46,'气象观察','更新山区天气','雨雾影响长焦画面，备选室内场景。','天气记录','河谷能见度'),
    (18,'灯光','试拍邮局内景','比较木窗外两组柔光布的效果。','布光图','用电表'),
    (66,'档案整理','核对站房的旧照片','检查照片署名和冲印时间。','档案目录','旧照清单'),
    (7,'调色','制作清晨调色样片','对齐河面和老街两段素材的白平衡。','调色备忘','试色小样'),
    (42,'混音','清理采访底噪','保留访谈中能听清的河水声。','混音记录','轨道表'),
    (5,'文字编辑','核对展签文字','把出镜者姓名和拍摄地点送回核对。','展签文稿','署名清单'),
    (63,'视觉设计','完成影展入口导视','比较两套字距在暗光下的辨识度。','导视方案','橱窗尺寸'),
    (23,'道具','还原老邮局的柜台','核对秤、印章和邮票的年代。','道具表','道具试摆'),
    (14,'展映统筹','确定首映场次','复核两场放映之间的换场时间。','场次安排','座位图'),
    (76,'放映','检查银幕和声道','在第一排和最后一排各听一遍。','设备检查','放映参数'),
    (11,'策展','确定照片排布','顺着信件的路线调整三组展品。','策展说明','展览顺序'),
    (2,'平面设计','定稿首映海报','核对竖版标题和底部署名。','海报样张','印刷尺寸'),
    (32,'字幕','校对方言对白','补上第三场邮局里的一句对答。','字幕校样','方言词表'),
    (100,'资料管理','整理影展交付材料','把定稿和过程资料分开存放。','交付目录','归档说明'),
]

def fill(demo):
    """Seed a saved 78-node layout with cross-row, waiting and shared links."""
    demo.people=[]
    demo.layout={}
    ids=[f'S{r[0]:03d}' for r in ROLES]
    for i,(number,role,title,plan,*files) in enumerate(ROLES):
        row,col=divmod(i,6)
        pid='1101' if row<2 else '1102'
        x,y=col*496, row*548+(118 if row else 0)
        demo.layout[ids[i]]=dict(x=x,y=y)
        peers=([i+1] if col<5 else [])+([i+6] if row<3 and col%2==0 else [])
        peers+={0:[2,4,9],2:[7,10,14],4:[8,16],8:[12,17],14:[19,22],17:[23],21:[11]}.get(i,[])
        links=[dict(home=ids[j],task='T1',kind='wait' if (i+j)%5==0 else 'assign') for j in peers]
        tasks=[]
        for n,name in enumerate(files):
            ref='Works/'+name+'.md'
            work=pid+'/'+ref
            waiting=n==0 and i%4==1
            tasks.append(dict(id='T'+str(n+1),title=title if n==0 else name,
                              state='waiting' if waiting else 'doing',plan=plan if n==0 else '',
                              waiting=plan if waiting else '',present=ref,work=work,artifact_ref='',
                              links=links if n==0 else [],intent=dict(links=[],stages=[])))
            demo.layout['work:'+work]=dict(x=x,y=y+260+n*118,fixed=False)
        demo.people.append(dict(pid=pid,id=ids[i],staff=ids[i],role=role,tasks=tasks,focus='T1',
                                error='',presence='active' if i%4 in (0,2) else 'sleeping'))
    # The photographer and weather observer also refer to the same shoot plan.
    for i in (5,10):
        demo.people[i]['tasks'].append(dict(demo.people[0]['tasks'][0],id='T4',links=[]))
    demo.active='vfd-console'
